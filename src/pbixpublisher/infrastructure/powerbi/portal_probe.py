"""Diagnóstico de SOLO LECTURA: ¿el portal de Power BI acepta el token de un cliente?

Consulta los códigos de inserción existentes de un informe (la misma llamada que el primer paso
de la receta). No crea ni modifica nada.
"""
from __future__ import annotations

import base64
import json
import uuid

import requests

from .template_engine import renderTemplate

DEFAULT_PROBE_URL = ("https://wabi-south-central-us-redirect.analysis.windows.net/snapshots/embed/"
                     "workspaces/{workspaceId}/reports/{reportId}/interactive")
DEFAULT_PROBE_HEADERS = {"X-PowerBI-HostEnv": "Power BI Web App"}
TOKEN_CLAIMS_SHOWN = ("aud", "appid", "app_displayname", "scp", "upn")


def describeToken(accessToken: str) -> dict:
    """Reclamaciones útiles para el diagnóstico. Nunca se muestra el token."""
    try:
        payload = accessToken.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except (IndexError, ValueError):
        return {"error": "El token no es un JWT legible."}
    return {name: claims[name] for name in TOKEN_CLAIMS_SHOWN if name in claims}


def probeRequestTemplate(recipeDefinition: dict | None) -> tuple[str, dict[str, str]]:
    """Usa la consulta de solo lectura de la receta configurada (primer GET sin cuerpo) si existe."""
    recipe = recipeDefinition or {}
    headers = recipe.get("staticHeaders") or DEFAULT_PROBE_HEADERS
    for step in recipe.get("steps", []):
        template = str(step.get("urlTemplate", ""))
        if (step.get("method", "GET").upper() == "GET" and step.get("bodyTemplate") is None
                and "{reportId}" in template and template.startswith("https://")):
            return template, headers
    return DEFAULT_PROBE_URL, headers


def probePortal(tokenProvider, workspaceId: str, reportId: str, urlTemplate: str = DEFAULT_PROBE_URL,
                staticHeaders: dict[str, str] | None = None, session=None) -> dict:
    accessToken = tokenProvider.getAccessToken()
    url = str(renderTemplate(urlTemplate, {"workspaceId": workspaceId, "reportId": reportId}))
    requestId = str(uuid.uuid4())
    response = (session or requests).get(url, timeout=60, headers={
        **(staticHeaders or DEFAULT_PROBE_HEADERS),
        "Authorization": f"Bearer {accessToken}",
        "ActivityId": str(uuid.uuid4()),
        "RequestId": requestId,
    })
    result: dict = {
        "request": f"GET {url}",
        "status": response.status_code,
        "requestId": response.headers.get("RequestId") or requestId,
        "token": describeToken(accessToken),
    }
    if response.status_code == 200:
        try:
            codes = response.json()
        except ValueError:
            codes = None
        if isinstance(codes, list):
            result["existingCodes"] = len(codes)
            result["activeCodes"] = sum(1 for code in codes if isinstance(code, dict) and code.get("disabled") is False)
        result["accepted"] = True
        result["conclusion"] = ("El portal ACEPTA el token de este cliente. Puede configurarlo en "
                                "portalRecipe.auth.clientId y generar enlaces públicos.")
    elif response.status_code in (401, 403):
        result["accepted"] = False
        result["conclusion"] = "El portal RECHAZA el token de este cliente; pruebe con otro."
    else:
        result["accepted"] = False
        result["conclusion"] = f"Respuesta inesperada del portal: {response.text[:500]}"
    return result
