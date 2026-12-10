"""Autenticación de las llamadas a la API.

- entra (recomendado): token Bearer de Microsoft Entra ID emitido para la API. Lo obtiene el
  conector personalizado de Power Automate / Power Apps (OAuth 2.0). Se valida firma, emisor,
  audiencia, inquilino y el permiso requerido (rol de aplicación o ámbito delegado).
- apiKey: encabezado X-Api-Key; más simple, útil para pruebas o integraciones sin Entra ID.
- basic: usuario y contraseña (encabezado Authorization: Basic). Es el esquema para el conector
  personalizado que llega por la puerta de enlace de datos local, que no admite OAuth ni clave de API.
  Las contraseñas se guardan como hash PBKDF2 en un archivo administrado con 'user set/remove/list'
  (o en una variable de entorno con 'hash-password'), nunca en texto plano.
- none: sin autenticación; solo se admite escuchando en 127.0.0.1 (pruebas locales).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Mapping

import jwt


class AuthenticationFailed(Exception):
    def __init__(self, statusCode: int, message: str, challenge: str = "Bearer") -> None:
        super().__init__(message)
        self.statusCode = statusCode
        self.message = message
        self.challenge = challenge


@dataclass(frozen=True)
class Principal:
    subject: str
    name: str
    clientId: str | None
    method: str


class IRequestAuthenticator(ABC):
    @abstractmethod
    def authenticate(self, headers: Mapping[str, str]) -> Principal: ...


class NoAuthenticator(IRequestAuthenticator):
    def authenticate(self, headers: Mapping[str, str]) -> Principal:
        return Principal("anonymous", "anonymous", None, "none")


class ApiKeyAuthenticator(IRequestAuthenticator):
    """Acepta varias claves (separadas por coma) para poder rotarlas sin cortar el servicio."""

    def __init__(self, apiKeys: list[str]) -> None:
        self.apiKeys = [key.strip() for key in apiKeys if key.strip()]
        if not self.apiKeys:
            raise ValueError("No hay claves de API configuradas.")

    def authenticate(self, headers: Mapping[str, str]) -> Principal:
        provided = headers.get("x-api-key") or ""
        for index, key in enumerate(self.apiKeys):
            if provided and hmac.compare_digest(provided.encode(), key.encode()):
                return Principal(f"api-key-{index + 1}", f"api-key-{index + 1}", None, "apiKey")
        raise AuthenticationFailed(401, "Clave de API ausente o inválida (encabezado X-Api-Key).")


PASSWORD_HASH_ALGORITHM = "pbkdf2_sha256"
PASSWORD_HASH_ITERATIONS = 600_000


def hashPassword(password: str, iterations: int = PASSWORD_HASH_ITERATIONS, salt: bytes | None = None) -> str:
    """Hash para guardar en la variable de entorno: pbkdf2_sha256$iteraciones$sal$hash (Base64)."""
    if not password:
        raise ValueError("La contraseña no puede estar vacía.")
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"{PASSWORD_HASH_ALGORITHM}${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verifyPassword(password: str, storedHash: str) -> bool:
    try:
        algorithm, iterations, salt, expected = storedHash.split("$")
        if algorithm != PASSWORD_HASH_ALGORITHM:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), base64.b64decode(salt), int(iterations))
        return hmac.compare_digest(digest, base64.b64decode(expected))
    except (ValueError, binascii.Error):
        return False


def parseBasicUsers(value: str) -> dict[str, str]:
    """'usuario1:hash1;usuario2:hash2' → {usuario: hash}. Varios usuarios permiten rotar sin cortar el servicio."""
    users: dict[str, str] = {}
    for entry in (value or "").split(";"):
        if not entry.strip():
            continue
        user, separator, storedHash = entry.strip().partition(":")
        if not separator or not user.strip() or not storedHash.startswith(PASSWORD_HASH_ALGORITHM + "$"):
            raise ValueError("Formato de usuarios Basic inválido: use 'usuario:hash' (generado con 'hash-password'), "
                             "separados por ';'.")
        users[user.strip()] = storedHash.strip()
    return users


class BasicAuthenticator(IRequestAuthenticator):
    """Usuario y contraseña con hash PBKDF2. Las verificaciones correctas se recuerdan unos minutos
    (por huella SHA-256 de las credenciales) para no recalcular el hash costoso en cada llamada."""

    def __init__(self, users: dict[str, str] | Callable[[], dict[str, str]], cacheSeconds: float = 600,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """users: diccionario fijo o función que devuelve los usuarios vigentes (archivo releído al cambiar).
        La huella de verificación incluye el hash guardado: rotar o eliminar un usuario lo revoca al instante."""
        if not callable(users) and not users:
            raise ValueError("No hay usuarios Basic configurados.")
        self._users = users if callable(users) else (lambda fixed=dict(users): fixed)
        self.cacheSeconds = cacheSeconds
        self.clock = clock
        self._verified: dict[str, float] = {}
        self._lock = threading.Lock()

    def authenticate(self, headers: Mapping[str, str]) -> Principal:
        header = headers.get("authorization") or ""
        scheme, _, encoded = header.partition(" ")
        if scheme.lower() != "basic" or not encoded:
            raise AuthenticationFailed(401, "Faltan las credenciales Basic (encabezado Authorization).", "Basic")
        try:
            user, separator, password = base64.b64decode(encoded.strip()).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError):
            raise AuthenticationFailed(401, "Credenciales Basic mal formadas.", "Basic") from None
        if not separator:
            raise AuthenticationFailed(401, "Credenciales Basic mal formadas.", "Basic")
        if not self._isValid(user, password):
            raise AuthenticationFailed(401, "Usuario o contraseña incorrectos.", "Basic")
        return Principal(user, user, None, "basic")

    def _isValid(self, user: str, password: str) -> bool:
        users = self._users()
        storedHash = users.get(user)
        if storedHash is None:
            # Mismo costo que una contraseña errónea: el tiempo de respuesta no revela qué usuarios existen.
            verifyPassword(password, self._dummyHash(users))
            return False
        fingerprint = hashlib.sha256(f"{user}\0{password}\0{storedHash}".encode("utf-8")).hexdigest()
        now = self.clock()
        with self._lock:
            verifiedAt = self._verified.get(fingerprint)
            if verifiedAt is not None and now - verifiedAt < self.cacheSeconds:
                return True
        if not verifyPassword(password, storedHash):
            return False
        with self._lock:
            self._verified[fingerprint] = now
        return True

    def _dummyHash(self, users: dict[str, str]) -> str:
        """Hash ficticio con las mismas iteraciones que los usuarios reales (se calcula una vez)."""
        iterations = PASSWORD_HASH_ITERATIONS
        for storedHash in users.values():
            parts = storedHash.split("$")
            if len(parts) == 4 and parts[1].isdigit():
                iterations = int(parts[1])
                break
        cached = getattr(self, "_dummy", None)
        if cached is None or cached[0] != iterations:
            cached = (iterations, hashPassword(secrets.token_urlsafe(16), iterations=iterations))
            self._dummy = cached
        return cached[1]


class EntraTokenAuthenticator(IRequestAuthenticator):
    def __init__(self, tenantId: str, audiences: list[str], requiredPermission: str,
                 allowedClientIds: list[str] | None = None,
                 keyResolver: Callable[[str], object] | None = None, leewaySeconds: int = 60) -> None:
        self.tenantId = tenantId.lower()
        self.audiences = audiences
        self.requiredPermission = requiredPermission
        self.allowedClientIds = {clientId.lower() for clientId in (allowedClientIds or [])}
        self.leewaySeconds = leewaySeconds
        self.issuers = {
            f"https://login.microsoftonline.com/{self.tenantId}/v2.0",
            f"https://sts.windows.net/{self.tenantId}/",
        }
        if keyResolver is None:
            jwksClient = jwt.PyJWKClient(
                f"https://login.microsoftonline.com/{self.tenantId}/discovery/v2.0/keys", cache_keys=True,
            )
            keyResolver = lambda token: jwksClient.get_signing_key_from_jwt(token).key  # noqa: E731
        self.keyResolver = keyResolver

    def authenticate(self, headers: Mapping[str, str]) -> Principal:
        authorization = headers.get("authorization") or ""
        if not authorization.lower().startswith("bearer "):
            raise AuthenticationFailed(401, "Falta el token Bearer de Microsoft Entra ID.")
        token = authorization[7:].strip()
        try:
            claims = jwt.decode(
                token, self.keyResolver(token), algorithms=["RS256"], audience=self.audiences,
                leeway=self.leewaySeconds, options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWTError as error:
            raise AuthenticationFailed(401, f"Token inválido: {error}") from error

        if claims.get("iss") not in self.issuers or str(claims.get("tid", "")).lower() != self.tenantId:
            raise AuthenticationFailed(401, "El token no fue emitido por el inquilino de la organización.")
        clientId = str(claims.get("azp") or claims.get("appid") or "").lower() or None
        if self.allowedClientIds and clientId not in self.allowedClientIds:
            raise AuthenticationFailed(403, "La aplicación cliente no está autorizada para usar la API.")
        roles = claims.get("roles") or []
        scopes = str(claims.get("scp") or "").split()
        if self.requiredPermission not in roles and self.requiredPermission not in scopes:
            raise AuthenticationFailed(403, f"Falta el permiso '{self.requiredPermission}'.")
        name = claims.get("preferred_username") or claims.get("upn") or claims.get("unique_name") or clientId or "desconocido"
        return Principal(str(claims.get("oid") or claims.get("sub")), str(name), clientId, "entra")
