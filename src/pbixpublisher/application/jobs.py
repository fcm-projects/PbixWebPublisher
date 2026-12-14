"""Casos de uso de la API: recibir solicitudes, procesarlas en segundo plano y despacharlas.

Flujo: SubmitPublicationUseCase (valida y encola, responde de inmediato) ->
JobDispatcher (carriles por tamaño y bloqueo por modelo) -> ProcessPublicationJobUseCase
(publica según el origen del archivo y notifica a los observadores).

Dos modos, según el origen del archivo:
- SharePoint: Power BI importa el archivo desde la biblioteca (crea un informe nuevo).
- Carpeta compartida: el servicio sube el archivo del servidor (reemplaza el informe si ya existe).
"""
from __future__ import annotations

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from ..domain.errors import ConfigurationError, InvalidRequestError, errorCodeFor
from ..domain.models import JobStatus, PbixPackage, PublicationJob, PublicationRequest, SourceFile, SourceKind
from ..domain.redaction import redactSecrets
from ..domain.policies import PublicationPolicy
from ..domain.ports import IJobObserver, IJobStore, ISharedFolderRepository, ISourceFileRepository
from .publish_report import PublishReportUseCase

ERROR_MESSAGE_MAX_LENGTH = 2000
SHARED_FOLDER_DISABLED = ("La carpeta compartida no está configurada en el servidor (sharedFolder.path). "
                          "Use la publicación desde SharePoint o solicite a TI que la habilite.")


def utcNow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class SubmissionOutcome:
    job: PublicationJob
    isDuplicate: bool


class ProcessPublicationJobUseCase:
    """Ejecuta un trabajo: publica el archivo según su origen y avisa a los observadores."""

    def __init__(
        self,
        jobStore: IJobStore,
        repository: ISourceFileRepository,
        publishUseCase: PublishReportUseCase,
        observers: list[IJobObserver] | None = None,
        clock: Callable[[], datetime] = utcNow,
        logger: logging.Logger | None = None,
        sharedFolder: ISharedFolderRepository | None = None,
    ) -> None:
        self.sharedFolder = sharedFolder
        self.jobStore = jobStore
        self.repository = repository
        self.publishUseCase = publishUseCase
        self.observers = observers or []
        self.clock = clock
        self.logger = logger or logging.getLogger(__name__)

    def execute(self, jobId: str) -> PublicationJob | None:
        job = self.jobStore.get(jobId)
        if job is None or job.status.isFinal:
            return job
        job.status = JobStatus.RUNNING
        job.startedAt = self.clock()
        job.attempts += 1
        self.jobStore.update(job)
        self._notify("onJobStarted", job)

        source = job.sourceFile
        try:
            if source.kind == SourceKind.SHARED_FOLDER:
                source = job.sourceFile = self._sharedFolder().waitUntilComplete(source)
            self.logger.info("Trabajo %s: publicando '%s' (%.1f MB) desde %s.", job.jobId, source.fileName,
                             source.sizeMb, "la carpeta compartida" if source.kind == SourceKind.SHARED_FOLDER
                             else "SharePoint")
            package = PbixPackage(
                fileName=source.fileName,
                displayName=source.displayName,
                sizeBytes=source.sizeBytes,
                sourceUri=source.webUrl,
                siteUrl=source.siteUrl,
                listId=source.listId,
                listItemId=source.listItemId,
                targetWorkspaceId=job.targetWorkspaceId,
                sourceItemId=source.itemId,
                contentTag=source.contentTag,
                changeSummary=job.request.changeSummary,
                targetFolderName=source.areaFolder,
                targetSubfolders=tuple(source.folderPath[1:]),
                sourceKind=source.kind,
                filePath=source.localPath,
            )
            result = self.publishUseCase.execute(package)
            job.applyResult(result)
            job.status = JobStatus.SUCCEEDED
            self._release(job.jobId, source)
        except Exception as error:  # el trabajo falla, el servicio sigue
            self.logger.exception("Trabajo %s falló.", job.jobId)
            job.status = JobStatus.FAILED
            job.errorCode = errorCodeFor(error)
            job.errorMessage = redactSecrets(str(error))[:ERROR_MESSAGE_MAX_LENGTH]  # sin firmas SAS ni tokens
        finally:
            job.finishedAt = self.clock()
            self.jobStore.update(job)

        self._notify("onJobFinished", job)
        return job

    def _sharedFolder(self) -> ISharedFolderRepository:
        if self.sharedFolder is None:
            raise ConfigurationError(SHARED_FOLDER_DISABLED)
        return self.sharedFolder

    def _release(self, jobId: str, source: SourceFile) -> None:
        """Tras publicar desde la carpeta compartida, la libera (el informe ya está en Power BI)."""
        if source.kind != SourceKind.SHARED_FOLDER or self.sharedFolder is None:
            return
        try:
            self.sharedFolder.release(source)
        except Exception as error:  # la publicación ya terminó bien; solo queda el archivo en la carpeta
            self.logger.warning("Trabajo %s: no se pudo liberar '%s' de la carpeta compartida (%s).",
                                jobId, source.fileName, error)

    def _notify(self, event: str, job: PublicationJob) -> None:
        for observer in self.observers:
            try:
                getattr(observer, event)(job)
            except Exception:  # un observador no debe afectar el resultado del trabajo
                self.logger.exception("El observador %s falló en %s del trabajo %s.",
                                      type(observer).__name__, event, job.jobId)


class JobDispatcher:
    """Ejecuta los trabajos en segundo plano con dos carriles y bloqueo por modelo.

    - Carril normal (maxParallel) y carril grande (maxParallelLarge, archivos de 1 GB o más).
    - Nunca se importan a la vez dos versiones del mismo modelo (área de trabajo + nombre).
    """

    def __init__(self, processUseCase: ProcessPublicationJobUseCase, policy: PublicationPolicy,
                 maxParallel: int = 3, maxParallelLarge: int = 1,
                 logger: logging.Logger | None = None) -> None:
        self.processUseCase = processUseCase
        self.policy = policy
        self.normalPool = ThreadPoolExecutor(max(1, maxParallel), thread_name_prefix="pbix")
        self.largePool = ThreadPoolExecutor(max(1, maxParallelLarge), thread_name_prefix="pbix-large")
        self.logger = logger or logging.getLogger(__name__)
        self._modelLocks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()
        self._pending = 0

    def enqueue(self, job: PublicationJob):
        pool = self.largePool if self.policy.isLargeFile(job.sourceFile.sizeBytes) else self.normalPool
        key = (job.targetWorkspaceId.lower(), job.sourceFile.displayName.casefold())
        with self._guard:
            self._pending += 1
        return pool.submit(self._run, job.jobId, key)

    def recover(self, jobStore: IJobStore) -> int:
        """Reencola los trabajos que quedaron pendientes o en curso por un reinicio del servicio."""
        recovered = 0
        for job in jobStore.listUnfinished():
            if job.status == JobStatus.RUNNING:
                job.status = JobStatus.QUEUED
                jobStore.update(job)
            self.enqueue(job)
            recovered += 1
        if recovered:
            self.logger.warning("Se reencolaron %d trabajo(s) pendientes de una ejecución anterior.", recovered)
        return recovered

    @property
    def pendingCount(self) -> int:
        with self._guard:
            return self._pending

    def shutdown(self, wait: bool = True) -> None:
        self.normalPool.shutdown(wait=wait)
        self.largePool.shutdown(wait=wait)

    def _run(self, jobId: str, key: tuple[str, str]) -> None:
        try:
            with self._lockFor(key):
                self.processUseCase.execute(jobId)
        except Exception:
            self.logger.exception("Error no controlado al procesar el trabajo %s.", jobId)
        finally:
            with self._guard:
                self._pending -= 1

    def _lockFor(self, key: tuple[str, str]) -> threading.Lock:
        with self._guard:
            return self._modelLocks.setdefault(key, threading.Lock())


class SubmitPublicationUseCase:
    """Valida la solicitud, localiza el archivo y encola el trabajo. Responde sin esperar la publicación.

    execute: archivo de SharePoint. executeSharedFolder: archivo de la carpeta compartida del servidor.
    """

    def __init__(
        self,
        repository: ISourceFileRepository,
        jobStore: IJobStore,
        policy: PublicationPolicy,
        dispatcher: JobDispatcher,
        defaultWorkspaceId: str | None,
        clock: Callable[[], datetime] = utcNow,
        idFactory: Callable[[], str] = lambda: uuid.uuid4().hex,
        sharedFolder: ISharedFolderRepository | None = None,
    ) -> None:
        self.sharedFolder = sharedFolder
        self.repository = repository
        self.jobStore = jobStore
        self.policy = policy
        self.dispatcher = dispatcher
        self.defaultWorkspaceId = defaultWorkspaceId
        self.clock = clock
        self.idFactory = idFactory
        self._lock = threading.Lock()

    def execute(self, request: PublicationRequest) -> SubmissionOutcome:
        if not request.reference.hasIdentifier():
            raise InvalidRequestError("Indique listItemId, driveItemId o filePath del archivo en SharePoint.")
        return self._enqueue(request, self.repository.resolve(request.reference))

    def executeSharedFolder(self, request: PublicationRequest) -> SubmissionOutcome:
        if not (request.sharedFolderPath or "").strip():
            raise InvalidRequestError("Indique filePath: la ruta del archivo dentro de la carpeta compartida.")
        if self.sharedFolder is None:
            raise ConfigurationError(SHARED_FOLDER_DISABLED)
        return self._enqueue(request, self.sharedFolder.resolve(request.sharedFolderPath))

    def _enqueue(self, request: PublicationRequest, sourceFile: SourceFile) -> SubmissionOutcome:
        self.policy.ensureFileAllowed(sourceFile.fileName, sourceFile.sizeBytes)
        workspaceId = self.policy.ensureCentralWorkspace(request.workspaceId, self.defaultWorkspaceId,
                                                         sourceFile.fileName)
        self.policy.ensureAreaFolder(sourceFile.areaFolder, sourceFile.fileName)
        with self._lock:  # evita dos trabajos para la misma versión del archivo
            existing = self.jobStore.findActive(sourceFile.itemId, sourceFile.contentTag)
            if existing is not None:
                return SubmissionOutcome(existing, isDuplicate=True)
            job = PublicationJob(
                jobId=self.idFactory(),
                status=JobStatus.QUEUED,
                request=request,
                sourceFile=sourceFile,
                targetWorkspaceId=workspaceId,
                createdAt=self.clock(),
            )
            self.jobStore.add(job)
        self.dispatcher.enqueue(job)
        return SubmissionOutcome(job, isDuplicate=False)
