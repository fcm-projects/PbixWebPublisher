import sqlite3
import threading
import time
import unittest
from datetime import datetime, timezone

from fakes import (
    OTHER_WORKSPACE, WORKSPACE, FakeFolderService, FakeRepository, MemoryRegistry, SlowPublisher,
    makeSource, tempDir, waitUntil,
)
from pbixpublisher.application.jobs import JobDispatcher, ProcessPublicationJobUseCase, SubmitPublicationUseCase
from pbixpublisher.application.publish_report import PublishReportUseCase
from pbixpublisher.domain.errors import InvalidRequestError, PolicyViolationError, SourceNotFoundError
from pbixpublisher.domain.models import FileReference, JobStatus, PublicationJob, PublicationRequest
from pbixpublisher.domain.policies import PublicationPolicy
from pbixpublisher.domain.ports import IJobObserver
from pbixpublisher.infrastructure.storage.sqlite_job_store import SqliteJobStore


class RecordingObserver(IJobObserver):
    def __init__(self, fail=False):
        self.started, self.finished, self.fail = [], [], fail

    def onJobStarted(self, job):
        self.started.append(job.jobId)

    def onJobFinished(self, job):
        if self.fail:
            raise RuntimeError("observador caído")
        self.finished.append((job.jobId, job.status))


def buildSystem(files, delay=0.02, maxParallel=3, maxParallelLarge=1, failFor=(), allowed=("*",), observers=None,
                gate=None):
    repository = FakeRepository(files)
    store = SqliteJobStore(tempDir() / "jobs.db")
    publisher = SlowPublisher(delay, failFor=failFor, gate=gate)
    policy = PublicationPolicy(allowedReportNames=allowed, largeFileThresholdBytes=1000)
    publish = PublishReportUseCase(publisher, MemoryRegistry(), policy, WORKSPACE,
                                      folderService=FakeFolderService())
    process = ProcessPublicationJobUseCase(store, repository, publish, tempDir(), observers or [])
    dispatcher = JobDispatcher(process, policy, maxParallel, maxParallelLarge)
    submit = SubmitPublicationUseCase(repository, store, policy, dispatcher, WORKSPACE)
    return submit, store, dispatcher, publisher, repository


def request(listItemId, **kwargs):
    return PublicationRequest(FileReference(listItemId=listItemId), **kwargs)


def allFinished(store, ids):
    return all(store.get(jobId).status.isFinal for jobId in ids)


class SubmitTests(unittest.TestCase):
    def testSubmitQueuesAndProcesses(self):
        submit, store, dispatcher, publisher, _ = buildSystem({1: makeSource()})
        outcome = submit.execute(request(1))
        self.assertFalse(outcome.isDuplicate)
        self.assertTrue(waitUntil(lambda: store.get(outcome.job.jobId).status.isFinal))
        job = store.get(outcome.job.jobId)
        self.assertEqual(job.status, JobStatus.SUCCEEDED)
        self.assertEqual(job.reportId, "rep-Ventas")
        self.assertIsNone(job.publicUrl)  # el trabajo solo publica; el enlace es otro endpoint
        dispatcher.shutdown()

    def testDuplicateActiveRequestReturnsSameJob(self):
        submit, store, dispatcher, publisher, _ = buildSystem({1: makeSource()}, delay=0.3)
        first = submit.execute(request(1))
        second = submit.execute(request(1))
        self.assertTrue(second.isDuplicate)
        self.assertEqual(first.job.jobId, second.job.jobId)
        waitUntil(lambda: allFinished(store, [first.job.jobId]))
        third = submit.execute(request(1))  # terminado el anterior, se acepta uno nuevo
        self.assertFalse(third.isDuplicate)
        dispatcher.shutdown()

    def testOnlyTheCentralWorkspaceIsAccepted(self):
        files = {1: makeSource(), 2: makeSource("item-2", "Stock.pbix")}
        submit, store, dispatcher, *_ = buildSystem(files)
        self.assertEqual(submit.execute(request(1)).job.targetWorkspaceId, WORKSPACE)
        self.assertEqual(submit.execute(request(2, workspaceId=WORKSPACE.upper())).job.targetWorkspaceId, WORKSPACE)
        with self.assertRaises(PolicyViolationError) as context:
            submit.execute(request(2, workspaceId=OTHER_WORKSPACE))
        self.assertIn("área de trabajo central de TI", str(context.exception))
        dispatcher.shutdown()

    def testFileMustBeInsideAnAreaFolder(self):
        submit, store, dispatcher, *_ = buildSystem({1: makeSource(folder=None)})
        with self.assertRaises(PolicyViolationError) as context:
            submit.execute(request(1))
        self.assertIn("raíz de la biblioteca", str(context.exception))
        self.assertEqual(store.listRecent(), [])
        dispatcher.shutdown()

    def testJobKeepsTheAreaFolder(self):
        submit, store, dispatcher, publisher, _ = buildSystem({1: makeSource(folder="Finanzas")})
        job = submit.execute(request(1)).job
        self.assertTrue(waitUntil(lambda: store.get(job.jobId).status.isFinal))
        self.assertEqual(store.get(job.jobId).status, JobStatus.SUCCEEDED)
        self.assertEqual(store.get(job.jobId).sourceFile.areaFolder, "Finanzas")
        self.assertEqual(publisher.lastFolderId, "folder-finanzas")
        dispatcher.shutdown()

    def testValidationErrorsAreRaisedBeforeQueueing(self):
        files = {1: makeSource(name="Notas.xlsx"), 2: makeSource("item-2", "Vacio.pbix", size=0)}
        submit, store, dispatcher, *_ = buildSystem(files)
        with self.assertRaises(InvalidRequestError):
            submit.execute(PublicationRequest(FileReference()))
        with self.assertRaises(SourceNotFoundError):
            submit.execute(request(99))
        with self.assertRaises(PolicyViolationError):
            submit.execute(request(1))
        with self.assertRaises(PolicyViolationError):
            submit.execute(request(2))
        with self.assertRaises(PolicyViolationError):
            submit.execute(request(1, workspaceId="no-es-guid"))
        self.assertEqual(store.listRecent(), [])
        dispatcher.shutdown()


class ProcessTests(unittest.TestCase):
    def testFailureIsRecordedAndObserversAreIsolated(self):
        recorder, broken = RecordingObserver(), RecordingObserver(fail=True)
        submit, store, dispatcher, *_ = buildSystem({1: makeSource()}, failFor={"Ventas"},
                                                     observers=[broken, recorder])
        job = submit.execute(request(1)).job
        self.assertTrue(waitUntil(lambda: store.get(job.jobId).status.isFinal))
        stored = store.get(job.jobId)
        self.assertEqual(stored.status, JobStatus.FAILED)
        self.assertEqual(stored.errorCode, "Unexpected")
        self.assertIn("Fallo simulado", stored.errorMessage)
        self.assertEqual(recorder.started, [job.jobId])
        self.assertTrue(waitUntil(lambda: recorder.finished == [(job.jobId, JobStatus.FAILED)]))
        dispatcher.shutdown()


class DispatcherTests(unittest.TestCase):
    def testFiveSimultaneousRequestsRespectLanes(self):
        files = {index: makeSource(f"item-{index}", f"R{index}.pbix") for index in range(1, 5)}
        files[5] = makeSource("item-5", "Produccion.pbix", size=2000)
        files[6] = makeSource("item-6", "Cierre.pbix", size=2000)
        gate = threading.Event()  # las publicaciones quedan "en curso" hasta liberar la señal
        submit, store, dispatcher, publisher, _ = buildSystem(files, maxParallel=3, maxParallelLarge=1, gate=gate)
        try:
            ids = [submit.execute(request(index)).job.jobId for index in files]
            # Con 4 normales y 2 grandes en cola, deben quedar exactamente 3 normales + 1 grande en curso.
            self.assertTrue(waitUntil(lambda: publisher.active == 4))
            time.sleep(0.3)  # margen para comprobar que no arranca un quinto trabajo
            self.assertEqual(publisher.active, 4)
            self.assertEqual(publisher.activeLarge, 1)
        finally:
            gate.set()
        self.assertTrue(waitUntil(lambda: allFinished(store, ids)))
        self.assertEqual(publisher.maxActive, 4)       # 3 normales + 1 grande
        self.assertEqual(publisher.maxActiveLarge, 1)  # nunca dos grandes a la vez
        self.assertTrue(all(store.get(jobId).status == JobStatus.SUCCEEDED for jobId in ids))
        dispatcher.shutdown()

    def testSameModelIsNeverImportedConcurrently(self):
        files = {1: makeSource("item-a", "Ventas.pbix"), 2: makeSource("item-b", "Ventas.pbix"),
                 3: makeSource("item-c", "Ventas.pbix")}
        submit, store, dispatcher, publisher, _ = buildSystem(files, delay=0.1)
        ids = [submit.execute(request(index)).job.jobId for index in files]
        self.assertTrue(waitUntil(lambda: allFinished(store, ids)))
        self.assertEqual(publisher.maxActivePerModel[(WORKSPACE, "Ventas")], 1)
        dispatcher.shutdown()

    def testRecoverRequeuesUnfinishedJobs(self):
        submit, store, dispatcher, publisher, repository = buildSystem({1: makeSource()})
        dispatcher.shutdown()
        interrupted = PublicationJob("job-x", JobStatus.RUNNING, request(1), makeSource(), WORKSPACE,
                                     datetime.now(timezone.utc), attempts=1)
        store.add(interrupted)
        _, _, freshDispatcher, *_ = buildSystem({1: makeSource()})
        freshDispatcher.processUseCase.jobStore = store
        freshDispatcher.processUseCase.repository = repository
        self.assertEqual(freshDispatcher.recover(store), 1)
        self.assertTrue(waitUntil(lambda: store.get("job-x").status == JobStatus.SUCCEEDED))
        self.assertEqual(store.get("job-x").attempts, 2)
        freshDispatcher.shutdown()


class SqliteJobStoreTests(unittest.TestCase):
    def testRoundTripAndActiveUniqueness(self):
        store = SqliteJobStore(tempDir() / "jobs.db")
        job = PublicationJob("job-1", JobStatus.QUEUED, request(7, changeSummary="Nueva medida"),
                             makeSource(), WORKSPACE, datetime.now(timezone.utc))
        store.add(job)
        loaded = store.get("job-1")
        self.assertEqual((loaded.request.reference.listItemId, loaded.request.changeSummary), (7, "Nueva medida"))
        self.assertEqual(loaded.sourceFile, job.sourceFile)
        self.assertEqual(store.findActive("item-1", "c1").jobId, "job-1")
        duplicate = PublicationJob("job-2", JobStatus.QUEUED, request(7), makeSource(), WORKSPACE, datetime.now(timezone.utc))
        with self.assertRaises(sqlite3.IntegrityError):
            store.add(duplicate)
        job.status = JobStatus.SUCCEEDED
        store.update(job)
        self.assertIsNone(store.findActive("item-1", "c1"))
        store.add(duplicate)  # ya no hay trabajo activo para esa versión
        self.assertEqual([j.jobId for j in store.listUnfinished()], ["job-2"])
        self.assertEqual(store.countByStatus(), {"Succeeded": 1, "Queued": 1})


if __name__ == "__main__":
    unittest.main()
