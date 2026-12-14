"""Caso de uso: generar o reutilizar el enlace público (Publish to web) de un informe ya publicado.

Es independiente de la publicación en el área de trabajo: el enlace expone datos en internet,
por lo que se solicita aparte (p. ej. después de una aprobación en Power Automate) y su falla
no afecta a la publicación.
"""
from __future__ import annotations

import logging
import threading
from collections import defaultdict

from ..domain.errors import ConfigurationError, InvalidRequestError, PolicyViolationError
from ..domain.models import FileReference, PublicEmbedLink, PublishedReport, PublicLinkResult
from ..domain.policies import PublicationPolicy
from ..domain.ports import (
    IEmbedRegistry, IPublicEmbedService, IPublicLinkObserver, IReportPublisher, ISourceFileRepository,
)


class CreatePublicLinkUseCase:
    def __init__(
        self,
        repository: ISourceFileRepository,
        publisher: IReportPublisher,
        registry: IEmbedRegistry,
        policy: PublicationPolicy,
        defaultWorkspaceId: str | None,
        embedService: IPublicEmbedService | None,
        observers: list[IPublicLinkObserver] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.registry = registry
        self.policy = policy
        self.defaultWorkspaceId = defaultWorkspaceId
        self.embedService = embedService
        self.observers = observers or []
        self.logger = logger or logging.getLogger(__name__)
        self._reportLocks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)
        self._locksGuard = threading.Lock()

    def execute(self, reference: FileReference) -> PublicLinkResult:
        if not reference.hasIdentifier():
            raise InvalidRequestError("Indique listItemId, driveItemId o filePath del archivo.")
        source = self.repository.resolve(reference)
        if not source.publishedReportId:
            raise PolicyViolationError(
                f"'{source.fileName}' todavía no está publicado en el área de trabajo. "
                "Publíquelo primero (POST /api/v1/sharepoint-imports) y luego solicite el enlace público."
            )
        workspaceId = self.policy.ensureCentralWorkspace(None, self.defaultWorkspaceId, source.fileName)
        result = self._createOrReuse(self.publisher.getReport(workspaceId, source.publishedReportId))
        for observer in self.observers:
            try:
                observer.onPublicLink(source, result)
            except Exception:  # el enlace ya existe; un fallo al registrarlo no debe perderlo
                self.logger.exception("El observador %s falló al registrar el enlace.", type(observer).__name__)
        return result

    def executeForReport(self, reportId: str) -> PublicLinkResult:
        """Enlace de un informe identificado por su ID (p. ej. publicado desde la carpeta compartida,
        que no tiene columna de SharePoint donde quede registrado el informe)."""
        if not (reportId or "").strip():
            raise InvalidRequestError("Indique el ID del informe.")
        workspaceId = self.policy.ensureCentralWorkspace(None, self.defaultWorkspaceId, reportId)
        return self._createOrReuse(self.publisher.getReport(workspaceId, reportId.strip()))

    def _createOrReuse(self, report: PublishedReport) -> PublicLinkResult:
        with self._lockFor(report.reportId):  # dos solicitudes simultáneas no deben crear dos códigos
            existing = self.registry.findByReportId(report.reportId)
            replaced = None
            if existing is not None and self._isActive(report, existing) is False:
                self.logger.warning(
                    "El enlace registrado de '%s' ya no existe o está desactivado en Power BI; se generará uno "
                    "nuevo. Enlace anterior: %s", report.reportName, existing.url)
                replaced, existing = existing, None
            if existing is not None:
                self.logger.info("El informe '%s' ya tenía enlace público; se reutiliza.", report.reportName)
                result = PublicLinkResult(report, existing, isNewLink=False)
            else:
                isAllowed, reason = self.policy.canMakePublic(report.reportName)
                if not isAllowed:
                    detail = " El enlace registrado anteriormente ya no existe en Power BI." if replaced else ""
                    raise PolicyViolationError((reason or "El informe no puede publicarse en la web.") + detail)
                if self.embedService is None:
                    raise ConfigurationError("El servicio de enlace público no está configurado (portalRecipe).")
                link = self.embedService.createPublicLink(report)
                self.registry.save(report, link)  # reemplaza el registro anterior si lo había
                self.logger.info("Enlace público generado para '%s': %s", report.reportName, link.url)
                result = PublicLinkResult(report, link, isNewLink=True, replacedLink=replaced)
        return result

    def findRegisteredLink(self, reportId: str) -> tuple[PublicEmbedLink | None, bool]:
        """Enlace registrado de un informe, confirmando que siga activo en Power BI.
        Devuelve (enlace, False) si está vigente o no se pudo verificar; (None, True) si ya no existe."""
        link = self.registry.findByReportId(reportId)
        if link is None:
            return None, False
        report = PublishedReport(self.defaultWorkspaceId or "", reportId, None, "")
        if self._isActive(report, link) is False:
            return None, True
        return link, False

    def _isActive(self, report: PublishedReport, link: PublicEmbedLink) -> bool | None:
        if self.embedService is None:
            return None  # sin receta no se puede verificar: se conserva el enlace registrado
        try:
            return self.embedService.isLinkActive(report, link)
        except Exception as error:  # la verificación nunca debe impedir responder
            self.logger.warning("No se pudo verificar el enlace de '%s' (%s); se conserva.", report.reportId, error)
            return None

    def _lockFor(self, reportId: str) -> threading.Lock:
        with self._locksGuard:
            return self._reportLocks[reportId.lower()]
