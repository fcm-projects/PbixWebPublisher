"""Clientes públicos de Microsoft que pueden pedir el token para la receta del portal.

Los endpoints internos del portal (snapshots/embed) rechazan con 401 los tokens emitidos para un
registro de aplicación propio, aunque esos mismos tokens sirvan para la API oficial de Power BI.
Por eso la receta puede usar, solo para ese paso, la sesión de un cliente oficial de Microsoft.

Es un uso NO soportado por Microsoft: el cliente o su aceptación en el portal pueden cambiar sin aviso.
Requiere la aprobación de TI (ver README, sección "Token para la receta del portal").
"""
from __future__ import annotations

import re
from pathlib import Path

GUID_PATTERN = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# alias -> (clientId, descripción)
KNOWN_PORTAL_CLIENTS: dict[str, tuple[str, str]] = {
    "powerbi-powershell": ("ea0616ba-638b-4df5-95b9-636659ae5121",
                           "Módulo oficial de PowerShell para Power BI (MicrosoftPowerBIMgmt)"),
    "azure-cli": ("04b07795-8ddb-461a-bbee-02f9e1bf7b46", "Microsoft Azure CLI"),
    "azure-powershell": ("1950a258-227b-4e31-a9cf-717495945fc2", "Microsoft Azure PowerShell"),
}


def resolvePortalClientId(value: str) -> str:
    """Acepta un alias conocido o un GUID; devuelve el clientId en minúsculas."""
    candidate = (value or "").strip()
    known = KNOWN_PORTAL_CLIENTS.get(candidate.casefold())
    if known:
        return known[0]
    if GUID_PATTERN.match(candidate):
        return candidate.lower()
    aliases = ", ".join(KNOWN_PORTAL_CLIENTS)
    raise ValueError(f"Cliente del portal '{value}' no válido: use un GUID o uno de estos alias: {aliases}.")


def describePortalClient(clientId: str) -> str:
    for alias, (knownId, description) in KNOWN_PORTAL_CLIENTS.items():
        if knownId == clientId.lower():
            return f"{description} [{alias}]"
    return "Cliente indicado por GUID"


def defaultPortalCachePath(baseDir: Path, clientId: str) -> Path:
    """Un caché por cliente, nombrado por su alias (o los 8 primeros caracteres del GUID):
    el diagnóstico y el servicio comparten la misma sesión."""
    alias = next((name for name, (knownId, _) in KNOWN_PORTAL_CLIENTS.items() if knownId == clientId.lower()),
                 clientId.lower()[:8])
    return baseDir / ".cache" / f"portal_session_{alias}.json"
