"""Obtención de tokens de Microsoft Entra ID con MSAL."""
from __future__ import annotations

import os
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

import msal

from ...domain.errors import AuthenticationError

POWER_BI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"


class ITokenProvider(ABC):
    @abstractmethod
    def getAccessToken(self) -> str: ...


def _authority(tenantId: str) -> str:
    return f"https://login.microsoftonline.com/{tenantId}"


class ServicePrincipalTokenProvider(ITokenProvider):
    """Token de aplicación (client credentials). Sirve para la API oficial de Imports."""

    def __init__(self, tenantId: str, clientId: str, clientSecret: str,
                 scopes: tuple[str, ...] = (POWER_BI_SCOPE,)) -> None:
        if not clientSecret:
            raise AuthenticationError("No se encontró el secreto del service principal.")
        self.scopes = list(scopes)
        self._lock = threading.Lock()
        self.app = msal.ConfidentialClientApplication(
            clientId, authority=_authority(tenantId), client_credential=clientSecret,
        )

    def getAccessToken(self) -> str:
        with self._lock:
            result = self.app.acquire_token_for_client(scopes=self.scopes)
        if "access_token" not in result:
            raise AuthenticationError(
                f"Service principal sin token: {result.get('error')} - {result.get('error_description')}"
            )
        return result["access_token"]


class DelegatedUserTokenProvider(ITokenProvider):
    """Token de usuario (cuenta de servicio). Necesario para la llamada interna del portal,
    porque los códigos de inserción quedan vinculados al usuario que los crea.

    El primer inicio de sesión es interactivo (device code); después se renueva en
    silencio con el refresh token guardado en caché.
    """

    def __init__(self, tenantId: str, clientId: str, username: str, cachePath: str | Path,
                 scopes: tuple[str, ...] = (POWER_BI_SCOPE,), loginCommand: str = "login") -> None:
        self.username = username
        self.clientId = clientId
        self.loginCommand = loginCommand
        self.scopes = list(scopes)
        self.cachePath = Path(cachePath)
        self._lock = threading.Lock()  # el caché y su archivo se comparten entre hilos
        self.cache = msal.SerializableTokenCache()
        if self.cachePath.exists():
            self.cache.deserialize(self.cachePath.read_text(encoding="utf-8"))
        self.app = msal.PublicClientApplication(
            clientId, authority=_authority(tenantId), token_cache=self.cache,
        )

    def withScopes(self, *scopes: str) -> "ITokenProvider":
        """Proveedor para otro recurso (p. ej. Microsoft Graph) que comparte la misma sesión,
        caché y bloqueo; evita que dos instancias sobrescriban el mismo archivo de caché."""
        return _ScopedDelegatedTokenProvider(self, list(scopes))

    def getAccessToken(self) -> str:
        return self._acquireSilently(self.scopes)

    def _acquireSilently(self, scopes: list[str]) -> str:
        with self._lock:
            accounts = self.app.get_accounts(username=self.username)
            result = self.app.acquire_token_silent(scopes, account=accounts[0]) if accounts else None
            self._persistCache()
        if not result or "access_token" not in result:
            raise AuthenticationError(
                f"No hay sesión válida para {self.username}. Ejecute el comando '{self.loginCommand}'."
            )
        return result["access_token"]

    def loginWithDeviceCode(self, output: Callable[[str], None] = print) -> None:
        flow = self.app.initiate_device_flow(scopes=self.scopes)
        if "user_code" not in flow:
            raise AuthenticationError(f"No se pudo iniciar el device code flow: {flow}")
        output(flow["message"])
        result = self.app.acquire_token_by_device_flow(flow)
        self._persistCache()
        if "access_token" not in result:
            raise AuthenticationError(
                f"Inicio de sesión fallido: {result.get('error')} - {result.get('error_description')}"
            )
        signedInUser = result.get("id_token_claims", {}).get("preferred_username", "")
        if signedInUser.casefold() != self.username.casefold():
            raise AuthenticationError(
                f"Se inició sesión como '{signedInUser}', pero la configuración espera '{self.username}'."
            )

    def _persistCache(self) -> None:
        if not self.cache.has_state_changed:
            return
        self.cachePath.parent.mkdir(parents=True, exist_ok=True)
        self.cachePath.write_text(self.cache.serialize(), encoding="utf-8")
        try:
            os.chmod(self.cachePath, 0o600)  # el caché contiene el refresh token
        except OSError:
            pass


class _ScopedDelegatedTokenProvider(ITokenProvider):
    def __init__(self, parent: DelegatedUserTokenProvider, scopes: list[str]) -> None:
        self.parent = parent
        self.scopes = scopes

    def getAccessToken(self) -> str:
        return self.parent._acquireSilently(self.scopes)
