"""Versión del portal de Power BI que exige la receta al crear un código (options.version).

Es el número de compilación de la web de Power BI y cambia con sus actualizaciones. La página pública
del visor (sin iniciar sesión) lo publica como `powerbi.build = '13.0.28522.1351'`, así que con
portalVersion = "auto" se detecta solo y se guarda unas horas. Si la detección falla se usa el valor
de respaldo configurado (portalVersionFallback) y queda registrado en el log.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Callable

import requests

from ...domain.errors import EmbedCodeError

AUTO = "auto"
DEFAULT_VERSION_PAGE = "https://app.powerbi.com/view?r="
DEFAULT_BUILD_PATTERN = r"powerbi\.build\s*=\s*['\"](\d+(?:\.\d+){2,3})['\"]"
MAX_BYTES_SCANNED = 3 * 1024 * 1024


class PortalVersionResolver:
    @staticmethod
    def fromRecipe(recipe: dict, **overrides) -> "PortalVersionResolver":
        """Desde la receta: portalVersion, portalVersionFallback y portalVersionSource {url, pattern, cacheHours}."""
        source = recipe.get("portalVersionSource") or {}
        return PortalVersionResolver(
            recipe.get("portalVersion") or "", recipe.get("portalVersionFallback"),
            pageUrl=source.get("url") or DEFAULT_VERSION_PAGE,
            ttlSeconds=float(source.get("cacheHours", 12)) * 3600,
            pattern=source.get("pattern") or DEFAULT_BUILD_PATTERN,
            **overrides,
        )

    def __init__(self, configured: str, fallback: str | None = None, pageUrl: str = DEFAULT_VERSION_PAGE,
                 ttlSeconds: float = 12 * 3600, fallbackRetrySeconds: float = 600, session=None,
                 pattern: str = DEFAULT_BUILD_PATTERN,
                 clock: Callable[[], float] = time.monotonic, logger: logging.Logger | None = None) -> None:
        self.configured = (configured or "").strip()
        self.fallback = (fallback or "").strip() or None
        self.pageUrl = pageUrl
        self.pattern = re.compile(pattern)
        if self.pattern.groups != 1:
            raise ValueError("portalVersionSource.pattern debe tener exactamente un grupo con la versión.")
        self.ttlSeconds = ttlSeconds
        self.fallbackRetrySeconds = fallbackRetrySeconds
        self.session = session or requests
        self.clock = clock
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._cached: tuple[float, float, dict] | None = None   # (momento, vigencia, descripción)

    @property
    def isAuto(self) -> bool:
        return self.configured.casefold() == AUTO

    def resolve(self) -> str:
        return self.describe()["value"]

    def describe(self) -> dict:
        """{"value", "source": config | app.powerbi.com | fallback, "error"?}"""
        if not self.isAuto:
            return {"value": self.configured, "source": "config"}
        with self._lock:
            now = self.clock()
            if self._cached and now - self._cached[0] < self._cached[1]:
                return self._cached[2]
            try:
                result = {"value": self._detect(), "source": "app.powerbi.com"}
                ttl = self.ttlSeconds
            except Exception as error:  # red, cambio de la página, etc.
                if not self.fallback:
                    raise EmbedCodeError(
                        f"No se pudo detectar la versión del portal ({error}) y no hay portalVersionFallback configurado."
                    ) from error
                self.logger.warning("No se pudo detectar la versión del portal (%s); se usa la de respaldo %s.",
                                    error, self.fallback)
                result = {"value": self.fallback, "source": "fallback", "error": str(error)[:300]}
                ttl = self.fallbackRetrySeconds
            self._cached = (now, ttl, result)
            return result

    def _detect(self) -> str:
        response = self.session.get(self.pageUrl, timeout=30, stream=True,
                                    headers={"Accept": "text/html", "User-Agent": "PbixWebPublisher"})
        try:
            if response.status_code != 200:
                raise RuntimeError(f"{self.pageUrl} respondió HTTP {response.status_code}")
            scanned = ""
            total = 0
            for chunk in response.iter_content(chunk_size=64 * 1024):
                total += len(chunk)
                scanned = scanned[-200:] + chunk.decode("utf-8", errors="ignore")
                match = self.pattern.search(scanned)
                if match:
                    return match.group(1)
                if total >= MAX_BYTES_SCANNED:
                    break
        finally:
            response.close()
        raise RuntimeError(f"la página no contiene el patrón {self.pattern.pattern}")
