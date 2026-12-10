"""Caso de uso: publicar un .pbix en el área de trabajo central (sin enlace público)."""
from __future__ import annotations

import logging

from ..domain.errors import PolicyViolationError
from ..domain.models import PbixPackage, PublicationResult
from ..domain.policies import PublicationPolicy
from ..domain.ports import IEmbedRegistry, IReportPublisher, IWorkspaceFolderService


class PublishReportUseCase:
    """Importa un .pbix en la carpeta de su área dentro del área de trabajo central.

    No crea enlaces públicos (eso es responsabilidad de CreatePublicLinkUseCase); solo informa
    el enlace vigente si el informe ya tenía uno, porque la republicación conserva el ID del informe.
    """

    def __init__(
        self,
        publisher: IReportPublisher,
        registry: IEmbedRegistry,
        policy: PublicationPolicy,
        defaultWorkspaceId: str | None,
        folderService: IWorkspaceFolderService | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.publisher = publisher
        self.registry = registry
        self.policy = policy
        self.defaultWorkspaceId = defaultWorkspaceId
        self.folderService = folderService
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, package: PbixPackage) -> PublicationResult:
        self.policy.ensureCanImport(package)
        workspaceId = self.policy.ensureCentralWorkspace(
            package.targetWorkspaceId, self.defaultWorkspaceId, package.fileName,
        )
        folderId = self._resolveFolder(package, workspaceId)

        self.logger.info(
            "Importando '%s' (%.1f MB) en el área de trabajo %s, carpeta '%s'.",
            package.fileName, package.sizeMb, workspaceId, package.targetFolderName or "(raíz)",
        )
        report = self.publisher.publish(package, workspaceId, folderId)
        self.logger.info("Reporte publicado: %s (%s).", report.reportName, report.reportId)
        return PublicationResult(report, self.registry.findByReportId(report.reportId))

    def _resolveFolder(self, package: PbixPackage, workspaceId: str) -> str | None:
        """Ubica la carpeta del área en Power BI y evita sobrescribir informes de otras carpetas.

        En el área única de TI dos áreas podrían usar el mismo nombre de archivo; como la
        importación sobrescribe por nombre, se rechaza si ese nombre ya pertenece a otra carpeta.
        La carpeta se crea solo después de validar, para no dejar carpetas vacías.
        """
        if not package.targetFolderName:
            return None
        if self.folderService is None:
            raise PolicyViolationError("El servicio de carpetas de Power BI no está configurado.")
        folderName = self.policy.ensureAreaFolder(package.targetFolderName, package.fileName)
        folderId = self.folderService.findFolderId(workspaceId, folderName)
        owners = self.folderService.findItemFolders(workspaceId, package.displayName)
        foreignOwners = [owner for owner in owners if folderId is None or (owner or "").lower() != folderId.lower()]
        if foreignOwners:
            raise PolicyViolationError(
                f"Ya existe un informe o modelo semántico llamado '{package.displayName}' en otra carpeta del "
                f"área de trabajo. Cambie el nombre del archivo antes de publicarlo desde la carpeta '{folderName}'."
            )
        if folderId is None:
            folderId = self.folderService.createFolder(workspaceId, folderName)
            self.logger.info("Se creó la carpeta '%s' en el área de trabajo %s.", folderName, workspaceId)
        return folderId
