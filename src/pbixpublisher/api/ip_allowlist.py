"""Filtro de IP de origen para la API (middleware ASGI).

Es la segunda capa de defensa detrás del Firewall de Windows: si alguien abre el puerto por error,
la API igual rechaza con 403 las conexiones de IP no autorizadas y deja constancia en el log.

- La lista se define en config.json, en api.allowedClientIps (IP sueltas o rangos CIDR).
- Lista vacía o ausente: sin restricción.
- 127.0.0.1, ::1 y las IP del propio servidor siempre se permiten: la puerta de enlace llama desde el mismo
  servidor, ya sea por 127.0.0.1 o por el nombre del servidor (que llega con la IP del servidor). Las IP propias
  se vuelven a leer cada minuto, y de inmediato ante una IP desconocida, para seguir un cambio por DHCP.
- La lista se relee cuando config.json cambia: agregar o quitar IP no requiere reiniciar la API.
  Si el archivo queda con un error, se conserva la última lista válida.
"""
from __future__ import annotations

import hashlib
import json
import logging
import socket
import threading
import time
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from pathlib import Path
from typing import Callable, Iterable

from fastapi.responses import JSONResponse

CONFIG_KEY = "allowedClientIps"
RELOAD_CHECK_SECONDS = 2.0
REJECTION_LOG_SECONDS = 60.0
MAX_TRACKED_REJECTIONS = 1000
LOCAL_REFRESH_SECONDS = 60.0
LOCAL_RETRY_SECONDS = 5.0

Network = IPv4Network | IPv6Network
Address = IPv4Address | IPv6Address


def parseAllowedNetworks(entries: object) -> tuple[Network, ...]:
    """Convierte la lista de config.json en redes; falla con un mensaje claro ante una entrada inválida."""
    if entries is None:
        return ()
    if not isinstance(entries, list):
        raise ValueError(f'api.{CONFIG_KEY} debe ser una lista de IP o rangos, por ejemplo ["10.10.1.25", "10.10.2.0/24"].')
    networks = []
    for entry in entries:
        text = str(entry).strip()
        try:
            networks.append(ip_network(text, strict=False))
        except ValueError:
            raise ValueError(f"api.{CONFIG_KEY}: '{entry}' no es una IP ni un rango válido "
                             "(use el formato 10.10.1.25 o 10.10.1.0/24).") from None
    return tuple(networks)


def normalizeAddress(host: str | None) -> Address | None:
    """IP de origen sin identificador de zona IPv6 y con ::ffff:a.b.c.d convertido a IPv4; None si no es una IP."""
    if not host:
        return None
    try:
        address = ip_address(host.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped:   # ::ffff:10.10.1.25 → 10.10.1.25
        return address.ipv4_mapped
    return address


def resolveOwnAddresses() -> frozenset[Address]:
    """IP asignadas a este equipo, según la resolución de su propio nombre (en Windows, todas sus interfaces)."""
    addresses = set()
    for info in socket.getaddrinfo(socket.gethostname(), None):
        address = normalizeAddress(str(info[4][0]))
        if address is not None and not address.is_loopback:
            addresses.add(address)
    return frozenset(addresses)


class LocalAddresses:
    """IP propias del servidor, releídas cada minuto y, ante una IP desconocida, como máximo cada 5 segundos."""

    def __init__(self, resolver: Callable[[], Iterable[Address]] = resolveOwnAddresses,
                 clock: Callable[[], float] = time.monotonic, refreshSeconds: float = LOCAL_REFRESH_SECONDS,
                 retrySeconds: float = LOCAL_RETRY_SECONDS, logger: logging.Logger | None = None) -> None:
        self.resolver = resolver
        self.clock = clock
        self.refreshSeconds = refreshSeconds
        self.retrySeconds = retrySeconds
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._addresses: frozenset[Address] = frozenset()
        self._lastRefresh = float("-inf")
        with self._lock:
            self._refresh(clock(), announce=False)

    @property
    def addresses(self) -> frozenset[Address]:
        return self._addresses

    def contains(self, address: Address) -> bool:
        with self._lock:
            now = self.clock()
            if now - self._lastRefresh >= self.refreshSeconds:
                self._refresh(now)
            if address in self._addresses:
                return True
            if now - self._lastRefresh >= self.retrySeconds:   # quizá la IP del servidor acaba de cambiar
                self._refresh(now)
            return address in self._addresses

    def describe(self) -> str:
        return ", ".join(sorted(str(address) for address in self._addresses)) or "ninguna detectada"

    def _refresh(self, now: float, announce: bool = True) -> None:
        self._lastRefresh = now
        try:
            current = frozenset(self.resolver())
        except OSError as error:
            self.logger.error("No se pudieron leer las IP del servidor (%s); se mantienen las anteriores.", error)
            return
        if current != self._addresses:
            self._addresses = current
            if announce:
                self.logger.warning("IP del propio servidor actualizadas: %s.", self.describe())


class IpAllowlist:
    def __init__(self, networks: Iterable[Network] = (), localAddresses: LocalAddresses | None = None) -> None:
        self.networks = tuple(networks)
        self.localAddresses = localAddresses

    @property
    def enabled(self) -> bool:
        return bool(self.networks)

    def isAllowed(self, host: str | None) -> bool:
        if not self.networks:
            return True
        address = normalizeAddress(host)
        if address is None:
            return False
        if address.is_loopback:
            return True
        if any(address in network for network in self.networks):
            return True
        return self.localAddresses is not None and self.localAddresses.contains(address)

    def describe(self) -> str:
        if not self.networks:
            return "sin restricción de IP"
        extra = " y las IP del propio servidor" if self.localAddresses is not None else ""
        return f"{len(self.networks)} IP/rango(s) permitidos, además de 127.0.0.1, ::1{extra}"


class ReloadingIpAllowlist:
    """Entrega la lista vigente; relee api.allowedClientIps cuando config.json cambia."""

    def __init__(self, configPath: Path, initial: Iterable[Network] = (), checkSeconds: float = RELOAD_CHECK_SECONDS,
                 clock: Callable[[], float] = time.monotonic, logger: logging.Logger | None = None,
                 localAddresses: LocalAddresses | None = None) -> None:
        self.configPath = Path(configPath)
        self.localAddresses = localAddresses
        self.checkSeconds = checkSeconds
        self.clock = clock
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._current = IpAllowlist(initial, localAddresses)
        self._lastCheck = clock()
        self._signature = self._fileSignature()

    def __call__(self) -> IpAllowlist:
        with self._lock:
            now = self.clock()
            if now - self._lastCheck >= self.checkSeconds:
                self._lastCheck = now
                self._reloadIfChanged()
            return self._current

    def _fileSignature(self) -> tuple | None:
        try:
            stat = self.configPath.stat()
            # Incluye un resumen del contenido: en Windows dos cambios seguidos pueden compartir fecha y tamaño.
            return stat.st_mtime_ns, stat.st_size, hashlib.sha256(self.configPath.read_bytes()).hexdigest()
        except OSError:
            return None

    def _reloadIfChanged(self) -> None:
        signature = self._fileSignature()
        if signature == self._signature or signature is None:
            return
        try:
            data = json.loads(self.configPath.read_text(encoding="utf-8"))
            networks = parseAllowedNetworks((data.get("api") or {}).get(CONFIG_KEY))
        except (OSError, ValueError, AttributeError) as error:
            self.logger.error("No se pudo leer api.%s de %s (%s); se mantiene la lista anterior.",
                              CONFIG_KEY, self.configPath.name, error)
            self._signature = signature
            return
        self._signature = signature
        if networks != self._current.networks:
            self._current = IpAllowlist(networks, self.localAddresses)
            self.logger.warning("Filtro de IP actualizado: %s.", self._current.describe())


class ClientIpFilterMiddleware:
    """Rechaza con 403, antes de autenticar o procesar nada, las conexiones de IP no autorizadas."""

    def __init__(self, app, allowlist: Callable[[], IpAllowlist], clock: Callable[[], float] = time.monotonic) -> None:
        self.app = app
        self.allowlist = allowlist
        self.clock = clock
        self.logger = logging.getLogger("pbixpublisher.api")
        self._lastLogged: dict[str, float] = {}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        host = client[0] if client else None
        if self.allowlist().isAllowed(host):
            await self.app(scope, receive, send)
            return
        self._logRejection(host, scope)
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = JSONResponse(status_code=403, content={"error": {
            "code": "IpNotAllowed", "message": "La IP de origen no está autorizada para usar esta API."}})
        await response(scope, receive, send)

    def _logRejection(self, host: str | None, scope) -> None:
        """Un aviso por IP cada minuto, para que un escaneo no llene el log."""
        key, now = host or "desconocida", self.clock()
        if now - self._lastLogged.get(key, float("-inf")) < REJECTION_LOG_SECONDS:
            return
        if len(self._lastLogged) >= MAX_TRACKED_REJECTIONS:
            self._lastLogged.clear()
        self._lastLogged[key] = now
        self.logger.warning("Conexión rechazada desde %s: %s %s (IP no incluida en api.%s).",
                            key, scope.get("method", "WS"), scope.get("path", ""), CONFIG_KEY)
