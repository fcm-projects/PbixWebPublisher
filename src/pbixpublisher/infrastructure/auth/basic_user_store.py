"""Usuarios de la autenticación Basic en un archivo administrado con comandos.

- Solo guarda hashes PBKDF2 (nunca contraseñas) y fechas de alta/cambio.
- Se administra con 'user set', 'user remove' y 'user list'; nadie edita el archivo a mano.
- La API lo relee sola cuando cambia: alta, rotación y baja se aplican sin reiniciar el servicio.
- Proteger el archivo con permisos NTFS para la cuenta del servicio y los administradores (ver README).
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import secrets
import string
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ...api.security import hashPassword, parseBasicUsers

FILE_VERSION = 1
MIN_PASSWORD_LENGTH = 16
GENERATED_PASSWORD_LENGTH = 32
RELOAD_CHECK_SECONDS = 2.0
REPLACE_ATTEMPTS = 10


def validateUserName(user: str) -> str:
    name = (user or "").strip()
    if not name or any(char in name for char in ":;") or len(name) > 100:
        raise ValueError("El usuario no puede estar vacío, superar 100 caracteres ni contener ':' o ';'.")
    return name


def generatePassword(length: int = GENERATED_PASSWORD_LENGTH) -> str:
    alphabet = string.ascii_letters + string.digits + "-_.~"
    return "".join(secrets.choice(alphabet) for _ in range(length))


class BasicUserStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    # ---------------------------------------------------------------- lectura
    def load(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        users = data.get("users") or {}
        parseBasicUsers(";".join(f"{name}:{entry['hash']}" for name, entry in users.items()))  # valida el formato
        return users

    def hashes(self) -> dict[str, str]:
        return {name: entry["hash"] for name, entry in self.load().items()}

    # ---------------------------------------------------------- administración
    def setUser(self, user: str, password: str) -> bool:
        """Crea el usuario o rota su contraseña. Devuelve True si era nuevo."""
        name = validateUserName(user)
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"Use una contraseña de al menos {MIN_PASSWORD_LENGTH} caracteres.")
        users = self.load()
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        isNew = name not in users
        users[name] = {
            "hash": hashPassword(password),
            "createdAt": users.get(name, {}).get("createdAt", now),
            "updatedAt": now,
            "updatedBy": getpass.getuser(),
        }
        self._save(users)
        return isNew

    def removeUser(self, user: str) -> bool:
        users = self.load()
        if users.pop(validateUserName(user), None) is None:
            return False
        self._save(users)
        return True

    def describe(self) -> list[dict]:
        return [{"user": name, "createdAt": entry.get("createdAt"), "updatedAt": entry.get("updatedAt"),
                 "updatedBy": entry.get("updatedBy")} for name, entry in sorted(self.load().items())]

    def _save(self, users: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporaryPath = self.path.with_suffix(".tmp")
        temporaryPath.write_text(json.dumps({"version": FILE_VERSION, "users": users}, indent=2), encoding="utf-8")
        try:
            os.chmod(temporaryPath, 0o600)  # en Windows los permisos se fijan con icacls (README)
        except OSError:
            pass
        for attempt in range(REPLACE_ATTEMPTS):  # escritura atómica: la API nunca lee un archivo a medias
            try:
                os.replace(temporaryPath, self.path)
                return
            except PermissionError:
                # En Windows el reemplazo falla si la API está leyendo el archivo en ese instante.
                if attempt == REPLACE_ATTEMPTS - 1:
                    raise
                time.sleep(0.2)


class ReloadingUserProvider:
    """Entrega los usuarios vigentes: los del archivo (releído cuando cambia) más los de la variable
    de entorno, si se usa. Si el archivo queda ilegible, conserva la última versión válida."""

    def __init__(self, store: BasicUserStore | None, environmentUsers: dict[str, str] | None = None,
                 checkSeconds: float = RELOAD_CHECK_SECONDS, clock=time.monotonic, logger=None) -> None:
        import logging

        self.store = store
        self.environmentUsers = dict(environmentUsers or {})
        self.checkSeconds = checkSeconds
        self.clock = clock
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._lastCheck = float("-inf")
        self._signature: tuple | None = None
        self._fileUsers: dict[str, str] = {}

    def __call__(self) -> dict[str, str]:
        with self._lock:
            now = self.clock()
            if self.store is not None and now - self._lastCheck >= self.checkSeconds:
                self._lastCheck = now
                self._reloadIfChanged()
            return {**self.environmentUsers, **self._fileUsers}

    def _reloadIfChanged(self) -> None:
        try:
            stat = self.store.path.stat()
            # La fecha y el tamaño no bastan: en Windows dos escrituras seguidas pueden tener la misma
            # fecha y una rotación no cambia el tamaño. El resumen del contenido detecta todo cambio.
            content = hashlib.sha256(self.store.path.read_bytes()).hexdigest()
            signature = (stat.st_mtime_ns, stat.st_size, content)
        except FileNotFoundError:
            signature = None
        except OSError:
            return  # archivo en uso (p. ej. reemplazo en curso): se conserva lo cargado y se reintenta luego
        if signature == self._signature:
            return
        try:
            self._fileUsers = self.store.hashes() if signature else {}
            self._signature = signature
            self.logger.info("Usuarios Basic cargados: %d.", len(self._fileUsers) + len(self.environmentUsers))
        except (ValueError, KeyError, json.JSONDecodeError) as error:
            self.logger.error("El archivo de usuarios Basic no es válido (%s); se mantienen los usuarios anteriores.", error)
