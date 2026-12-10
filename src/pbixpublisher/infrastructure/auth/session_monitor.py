"""Verifica, sin intervención, que las sesiones de la API sigan vigentes.

Cada verificación pide un token en silencio (desde el caché; MSAL lo renueva si hace falta).
Si una sesión vence, el estado del servicio lo informa con el comando que debe ejecutarse,
para que un flujo programado avise a TI en lugar de que alguien revise a mano.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from ...domain.errors import AuthenticationError

STATUS_OK = "ok"
STATUS_EXPIRED = "expired"
STATUS_ERROR = "error"


@dataclass(frozen=True)
class SessionCheck:
    name: str               # "principal" | "portal"
    description: str
    provider: object        # cualquier objeto con getAccessToken()
    loginCommand: str | None


class SessionMonitor:
    def __init__(self, checks: list[SessionCheck], cacheSeconds: float = 60.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.checks = list(checks)
        self.cacheSeconds = cacheSeconds
        self.clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, list[dict]] | None = None

    def status(self) -> list[dict]:
        with self._lock:
            now = self.clock()
            if self._cached and now - self._cached[0] < self.cacheSeconds:
                return self._cached[1]
            results = [self._check(check) for check in self.checks]
            self._cached = (now, results)
            return results

    @staticmethod
    def _check(check: SessionCheck) -> dict:
        try:
            check.provider.getAccessToken()
            status, message = STATUS_OK, None
        except AuthenticationError as error:
            status = STATUS_EXPIRED
            message = (f"Sesión vencida o inexistente. Ejecute '{check.loginCommand}' en el servidor."
                       if check.loginCommand else f"Credencial no válida: {error}")
        except Exception as error:  # red, Entra ID no disponible, etc.: no es necesariamente una sesión vencida
            status = STATUS_ERROR
            message = f"No se pudo verificar la sesión ({type(error).__name__}): {error}"[:500]
        return {"name": check.name, "description": check.description, "status": status,
                "loginCommand": check.loginCommand, "message": message}


def overallStatus(sessions: list[dict]) -> str:
    return "ok" if all(session["status"] == STATUS_OK for session in sessions) else "degraded"
