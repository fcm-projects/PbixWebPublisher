"""Construcción e inspección de enlaces públicos de Power BI.

Formato confirmado con enlaces reales (07/12/2026): el parámetro r de https://app.powerbi.com/view?r=...
es un JSON en Base64 con k (clave del código), t (tenant) y c (número de clúster).
La URL base y el contenido del JSON se pueden cambiar en portalRecipe.publicLink.
"""
from __future__ import annotations

import base64
import html
import json
from urllib.parse import parse_qs, quote, urlparse

from .template_engine import renderTemplate

PUBLIC_VIEW_BASE_URL = "https://app.powerbi.com/view?r="
DEFAULT_LINK_PAYLOAD = {"k": "{key}", "t": "{tenantId}", "c": "{clusterNumber}"}
DEFAULT_IFRAME_WIDTH = 1140
DEFAULT_IFRAME_HEIGHT = 541.25


def buildPublicUrl(resourceKey: str, tenantId: str, clusterNumber: int, baseUrl: str = PUBLIC_VIEW_BASE_URL,
                   payloadTemplate: dict | None = None) -> str:
    values = {"key": resourceKey, "tenantId": tenantId, "clusterNumber": clusterNumber}
    payload = json.dumps(renderTemplate(payloadTemplate or DEFAULT_LINK_PAYLOAD, values), separators=(",", ":"))
    token = base64.b64encode(payload.encode("utf-8")).decode("ascii")
    return baseUrl + quote(token, safe="")


def decodePublicUrl(url: str) -> dict:
    query = parse_qs(urlparse(url).query)
    if "r" not in query:
        raise ValueError("La URL no contiene el parámetro 'r'.")
    token = query["r"][0].replace(" ", "+")  # parse_qs convierte '+' en espacio
    padded = token + "=" * (-len(token) % 4)
    return json.loads(base64.b64decode(padded).decode("utf-8"))


def buildIframeHtml(url: str, title: str, width: float = DEFAULT_IFRAME_WIDTH,
                    height: float = DEFAULT_IFRAME_HEIGHT) -> str:
    return (
        f'<iframe title="{html.escape(title)}" width="{width}" height="{height}" '
        f'src="{html.escape(url)}" frameborder="0" allowFullScreen="true"></iframe>'
    )
