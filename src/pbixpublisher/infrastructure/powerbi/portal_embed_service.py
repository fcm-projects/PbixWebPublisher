"""Adaptador NO DOCUMENTADO: reproduce las solicitudes que hace el portal de Power BI
al pulsar "Publicar en la web".

Toda la parte frágil vive en la configuración (PortalEmbedRecipe), no en el código:
cuando Microsoft cambie el endpoint, se vuelve a capturar y se actualiza el JSON.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import logging

from ...domain.errors import EmbedCodeError
from ...domain.models import PublicEmbedLink, PublishedReport
from ...domain.ports import IPublicEmbedService
from ..http.authorized_http_client import ExternalApiError
from .embed_link_codec import (
    DEFAULT_IFRAME_HEIGHT, DEFAULT_IFRAME_WIDTH, DEFAULT_LINK_PAYLOAD, PUBLIC_VIEW_BASE_URL, buildIframeHtml,
    buildPublicUrl, decodePublicUrl)
from .http_client import PowerBiHttpClient
from .portal_version import PortalVersionResolver
from .template_engine import TemplateError, extractPath, renderTemplate


@dataclass(frozen=True)
class PortalRequestStep:
    """Una solicitud capturada. 'extract' guarda valores de la respuesta en variables.

    skipIfDefined: omite el paso si la variable ya existe (p. ej. el informe ya tenía código).
    optional:      si la extracción no encuentra el valor, sigue sin error (la variable queda sin definir).
    """

    name: str
    method: str
    urlTemplate: str
    bodyTemplate: object = None
    headers: dict[str, str] = field(default_factory=dict)
    extract: dict[str, str] = field(default_factory=dict)
    skipIfDefined: str | None = None
    optional: bool = False

    @staticmethod
    def fromDict(data: dict) -> "PortalRequestStep":
        return PortalRequestStep(
            name=data["name"],
            method=data.get("method", "GET").upper(),
            urlTemplate=data["urlTemplate"],
            bodyTemplate=data.get("bodyTemplate"),
            headers=data.get("headers", {}),
            extract=data.get("extract", {}),
            skipIfDefined=data.get("skipIfDefined"),
            optional=bool(data.get("optional", False)),
        )


@dataclass(frozen=True)
class PortalEmbedRecipe:
    """Secuencia de pasos capturados y la variable final que contiene el enlace o la clave."""

    steps: tuple[PortalRequestStep, ...]
    linkVariable: str
    tenantId: str
    clusterNumber: int | None = None
    staticHeaders: dict[str, str] = field(default_factory=dict)
    portalVersion: str | None = None          # "auto" o un número fijo; disponible como {portalVersion}
    portalVersionFallback: str | None = None  # respaldo si la detección automática falla
    definition: dict = field(default_factory=dict)  # receta completa (portalVersionSource, publicLink)

    @property
    def linkCheck(self) -> dict:
        """{step, path, inactiveWhen}: cómo confirmar que un enlace registrado sigue activo."""
        return self.definition.get("linkCheck") or {}

    @property
    def publicLink(self) -> dict:
        """{baseUrl, payload, iframeWidth, iframeHeight}: formato del enlace público y del iframe."""
        return self.definition.get("publicLink") or {}

    @staticmethod
    def fromDict(data: dict, tenantId: str) -> "PortalEmbedRecipe":
        steps = tuple(PortalRequestStep.fromDict(step) for step in data.get("steps", []))
        if not steps:
            raise ValueError("portalRecipe no tiene pasos configurados.")
        return PortalEmbedRecipe(
            steps=steps,
            linkVariable=data["linkVariable"],
            tenantId=tenantId,
            clusterNumber=data.get("clusterNumber"),
            staticHeaders=data.get("staticHeaders", {}),
            portalVersion=data.get("portalVersion") or None,
            portalVersionFallback=data.get("portalVersionFallback") or None,
            definition=data,
        )


class PortalPublicEmbedService(IPublicEmbedService):
    def __init__(self, httpClient: PowerBiHttpClient, recipe: PortalEmbedRecipe,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc).replace(microsecond=0),
                 versionResolver: PortalVersionResolver | None = None) -> None:
        self.httpClient = httpClient
        self.recipe = recipe
        self.clock = clock
        if versionResolver is None and recipe.portalVersion:
            versionResolver = PortalVersionResolver.fromRecipe(recipe.definition or {
                "portalVersion": recipe.portalVersion, "portalVersionFallback": recipe.portalVersionFallback})
        self.versionResolver = versionResolver
        self.logger = logging.getLogger(__name__)

    def _baseVariables(self, report: PublishedReport) -> dict[str, object]:
        return {
            "workspaceId": report.workspaceId,
            "reportId": report.reportId,
            "datasetId": report.datasetId or "",
            "reportName": report.reportName,
            "tenantId": self.recipe.tenantId,
        }

    def isLinkActive(self, report: PublishedReport, link: PublicEmbedLink) -> bool | None:
        """Consulta de solo lectura (paso de la receta indicado en linkCheck) para saber si el código
        del enlace registrado sigue activo. Ante cualquier error responde None: no se descarta un
        enlace que podría seguir vigente."""
        check = self.recipe.linkCheck
        try:
            key = self._keyFromUrl(link.url)
            step = self._checkStep(check.get("step"))
            variables = {**self._baseVariables(report), "key": key}
            url, body, headers = self._buildRequest(step, variables)
            response = self.httpClient.request(step.method, url, json=body, headers=headers)
            document = response.json() if response.content else []
        except Exception as error:
            self.logger.warning("No se pudo verificar si el enlace de %s sigue activo (%s); se conserva.",
                                report.reportId, error)
            return None
        try:
            value = extractPath(document, check.get("path") or "[objectId={key}].disabled", variables)
        except TemplateError:
            return False  # el código ya no figura: fue eliminado en Power BI
        return value != check.get("inactiveWhen", True)

    def _checkStep(self, name: str | None) -> PortalRequestStep:
        for step in self.recipe.steps:
            if name and step.name == name:
                return step
            if not name and step.method == "GET" and step.bodyTemplate is None and "{reportId}" in step.urlTemplate:
                return step
        raise EmbedCodeError(f"linkCheck: no se encontró el paso '{name or 'GET de consulta'}' en la receta.")

    def _keyFromUrl(self, url: str) -> str:
        payloadTemplate = self.recipe.publicLink.get("payload") or DEFAULT_LINK_PAYLOAD
        keyField = next((field for field, value in payloadTemplate.items() if value == "{key}"), None)
        payload = decodePublicUrl(url)
        if keyField is None or keyField not in payload:
            raise EmbedCodeError("El enlace registrado no contiene la clave del código.")
        return str(payload[keyField])

    def createPublicLink(self, report: PublishedReport) -> PublicEmbedLink:
        variables = self._baseVariables(report)
        if self.versionResolver is not None:
            variables["portalVersion"] = self.versionResolver.resolve()
        for step in self.recipe.steps:
            self._runStep(step, variables)

        if self.recipe.linkVariable not in variables:
            raise EmbedCodeError(f"Ningún paso definió la variable '{self.recipe.linkVariable}'.")
        url = self._toPublicUrl(str(variables[self.recipe.linkVariable]))
        link = self.recipe.publicLink
        iframe = buildIframeHtml(url, report.reportName, link.get("iframeWidth", DEFAULT_IFRAME_WIDTH),
                                 link.get("iframeHeight", DEFAULT_IFRAME_HEIGHT))
        return PublicEmbedLink(report.reportId, url, iframe, self.clock())

    def _runStep(self, step: PortalRequestStep, variables: dict[str, object]) -> None:
        if step.skipIfDefined and step.skipIfDefined in variables:
            return
        url, body, headers = self._buildRequest(step, variables)

        try:
            response = self.httpClient.request(step.method, url, json=body, headers=headers)
        except ExternalApiError as error:
            if error.statusCode in (401, 403):
                raise EmbedCodeError(
                    f"Paso '{step.name}': el portal de Power BI rechazó el token (HTTP {error.statusCode}, "
                    f"RequestId {error.requestId}). Los endpoints internos del portal no aceptan tokens del "
                    "registro de aplicación propio: configure portalRecipe.auth.clientId, ejecute "
                    "'login --portal' y valide con 'portal-probe' (ver README)."
                ) from error
            if error.statusCode == 400 and "version" in str(error).casefold():
                raise EmbedCodeError(
                    f"Paso '{step.name}': el portal rechazó la versión enviada "
                    f"({variables.get('portalVersion', 'sin versión')}). Revise portalVersion y "
                    f"portalVersionFallback en portalRecipe; 'portal-probe' muestra la versión detectada. "
                    f"Detalle: {error}"
                ) from error
            raise
        document = response.json() if response.content else {}
        for variableName, path in step.extract.items():
            try:
                variables[variableName] = extractPath(document, path, variables)
            except TemplateError as error:
                if step.optional:
                    continue
                raise EmbedCodeError(f"Paso '{step.name}': {error}") from error

    def _buildRequest(self, step: PortalRequestStep, variables: dict[str, object]) -> tuple[str, object, dict]:
        try:
            url = str(renderTemplate(step.urlTemplate, variables))
            body = renderTemplate(step.bodyTemplate, variables) if step.bodyTemplate is not None else None
            headers = {
                **self.recipe.staticHeaders,
                "ActivityId": str(uuid.uuid4()),
                **renderTemplate(step.headers, variables),  # type: ignore[arg-type]
            }
        except TemplateError as error:
            raise EmbedCodeError(f"Paso '{step.name}': {error}") from error
        return url, body, headers

    def _toPublicUrl(self, linkValue: str) -> str:
        if linkValue.startswith("http"):
            return linkValue
        if self.recipe.clusterNumber is None:
            raise EmbedCodeError(
                "La respuesta devolvió una clave y no una URL; configure 'clusterNumber' en portalRecipe."
            )
        link = self.recipe.publicLink
        return buildPublicUrl(linkValue, self.recipe.tenantId, self.recipe.clusterNumber,
                              link.get("baseUrl") or PUBLIC_VIEW_BASE_URL, link.get("payload"))
