"""Caso de uso: publicar un .pbix en el área de trabajo central (sin enlace público)."""
from __future__ import annotations

import logging

from ..domain.errors import ConfigurationError, PolicyViolationError
from ..domain.models import PbixPackage, PublicationResult, SourceKind
from ..domain.policies import PublicationPolicy
from ..domain.ports import IEmbedRegistry, IReportPublisher, IWorkspaceFolderService


class PublishReportUseCase:
    """Importa un .pbix en la carpeta de su área dentro del área de trabajo central.

    publisher:       modo SharePoint (Power BI importa el archivo desde la biblioteca).
    uploadPublisher: modo carpeta compartida (el servicio sube el archivo y reemplaza el informe si existe).
    No crea enlaces públicos (eso es responsabilidad de CreatePublicLinkUseCase); solo informa
    el enlace vigente si el informe publicado ya tiene uno registrado.
    """

    def __init__(
        self,
        publisher: IReportPublisher,
        registry: IEmbedRegistry,
        policy: PublicationPolicy,
        defaultWorkspaceId: str | None,
        folderService: IWorkspaceFolderService | None = None,
        logger: logging.Logger | None = None,
        mirrorSubfolders: bool = False,
        uploadPublisher: IReportPublisher | None = None,
    ) -> None:
        self.uploadPublisher = uploadPublisher
        self.mirrorSubfolders = mirrorSubfolders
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
        existing = self._existingReportIds(package, workspaceId)

        self.logger.info(
            "Importando '%s' (%.1f MB) en el área de trabajo %s, carpeta '%s'.",
            package.fileName, package.sizeMb, workspaceId, self._folderLabel(package),
        )
        report = self._publisherFor(package).publish(package, workspaceId, folderId)
        self.logger.info("Reporte publicado: %s (%s).", report.reportName, report.reportId)
        duplicateCreated, notice = self._describeExisting(package, report.reportId, existing)
        if duplicateCreated:
            self.logger.warning("'%s': %s", package.displayName, notice)
        return PublicationResult(report, self.registry.findByReportId(report.reportId),
                                 existingReportIds=tuple(existing), duplicateCreated=duplicateCreated, notice=notice)

    def _existingReportIds(self, package: PbixPackage, workspaceId: str) -> list[str]:
        """Informes con el mismo nombre que ya hay en el área (los de otras áreas ya se rechazaron)."""
        if self.folderService is None:
            return []
        return self.folderService.findReportIds(workspaceId, package.displayName)

    @staticmethod
    def _describeExisting(package: PbixPackage, reportId: str, existing: list[str]) -> tuple[bool, str | None]:
        """Aviso cuando ya existía un informe con el mismo nombre: duplicado (SharePoint) o reemplazo (carpeta)."""
        previous = [item for item in existing if item.lower() != reportId.lower()]
        if not existing:
            return False, None
        if not previous:
            return False, (f"Se reemplazó el informe existente '{package.displayName}': "
                           f"conserva su ID y su enlace público.")
        ids = ", ".join(previous)
        if len(previous) == 1:
            before = f"Ya existía un informe llamado '{package.displayName}' en esta área (ID {ids})."
        else:
            before = f"Ya existían {len(previous)} informes llamados '{package.displayName}' en esta área (ID {ids})."
        return True, (f"{before} La importación desde SharePoint creó uno nuevo, con otro ID, junto al anterior; "
                      f"el enlace público, si lo tiene, sigue en el anterior. "
                      f"Para actualizar un informe sin duplicarlo, publíquelo desde la carpeta compartida.")

    def _publisherFor(self, package: PbixPackage) -> IReportPublisher:
        if package.sourceKind == SourceKind.SHARED_FOLDER:
            if self.uploadPublisher is None:
                raise ConfigurationError("La publicación desde la carpeta compartida no está configurada.")
            return self.uploadPublisher
        return self.publisher

    def _resolveFolder(self, package: PbixPackage, workspaceId: str) -> str | None:
        """Ubica la carpeta del área en Power BI y evita sobrescribir informes de otras carpetas.

        En el área única de TI dos áreas podrían usar el mismo nombre de archivo; como la subida desde la
        carpeta compartida reemplaza por nombre, se rechaza si ese nombre ya pertenece a otra carpeta.
        La carpeta se crea solo después de validar, para no dejar carpetas vacías.
        """
        if not package.targetFolderName:
            return None
        if self.folderService is None:
            raise PolicyViolationError("El servicio de carpetas de Power BI no está configurado.")
        folderName = self.policy.ensureAreaFolder(package.targetFolderName, package.fileName)
        if self.mirrorSubfolders:
            return self._resolveFolderPath(package, workspaceId, folderName)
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

    def _folderLabel(self, package: PbixPackage) -> str:
        if not package.targetFolderName:
            return "(raíz)"
        parts = [package.targetFolderName, *(package.targetSubfolders if self.mirrorSubfolders else ())]
        return "/".join(parts)

    def _resolveFolderPath(self, package: PbixPackage, workspaceId: str, folderName: str) -> str:
        """Réplica de subcarpetas (sharePoint.mirrorSubfolders).

        Si el informe ya existe en cualquier carpeta de la misma área, se reemplaza donde está (no se mueve ni
        se duplica): así los informes publicados antes de activar la réplica siguen en su lugar, y uno movido a
        mano en Power BI se mantiene ahí. Si existe en otra área, se rechaza como siempre. Los nuevos se crean
        en la ruta completa, creando las subcarpetas que falten.
        """
        subfolders = [self.policy.ensureAreaFolder(name, package.fileName) for name in package.targetSubfolders]
        areaId = self.folderService.findFolderId(workspaceId, folderName)
        areaTree = set()
        if areaId:
            areaTree = {areaId.lower()} | self.folderService.descendantFolderIds(workspaceId, areaId)
        owners = self.folderService.findItemFolders(workspaceId, package.displayName)
        foreignOwners = [owner for owner in owners if (owner or "").lower() not in areaTree]
        if foreignOwners:
            raise PolicyViolationError(
                f"Ya existe un informe o modelo semántico llamado '{package.displayName}' en otra carpeta del "
                f"área de trabajo. Cambie el nombre del archivo antes de publicarlo desde la carpeta '{folderName}'."
            )
        if owners:
            current = owners[0]
            self.logger.info("'%s' ya existe en el área '%s'; se reemplaza en su carpeta actual.",
                             package.displayName, folderName)
            return current
        folderId = areaId or self.folderService.createFolder(workspaceId, folderName)
        for name in subfolders:
            folderId = self.folderService.createChildFolder(workspaceId, folderId, name)
        if subfolders:
            self.logger.info("Carpeta de destino: '%s'.", "/".join([folderName, *subfolders]))
        return folderId
