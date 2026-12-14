"""Almacén de trabajos en SQLite (archivo local, sin servidor de base de datos).

- Sobrevive a reinicios: los trabajos pendientes se reencolan al iniciar el servicio.
- Índice único parcial: no puede haber dos trabajos activos para la misma versión de un archivo.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import asdict, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ...domain.models import FileReference, JobStatus, PublicationJob, PublicationRequest, SourceFile, SourceKind
from ...domain.ports import IJobStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    jobId TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    itemId TEXT NOT NULL,
    contentTag TEXT NOT NULL,
    fileName TEXT,
    createdAt TEXT NOT NULL,
    finishedAt TEXT,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ixJobsStatus ON jobs(status);
CREATE INDEX IF NOT EXISTS ixJobsCreated ON jobs(createdAt);
CREATE UNIQUE INDEX IF NOT EXISTS uxJobsActive ON jobs(itemId, contentTag) WHERE status IN ('Queued', 'Running');
"""
ACTIVE_STATUSES = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


def _toIso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _fromIso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def jobToDict(job: PublicationJob) -> dict:
    data = asdict(job)
    data["status"] = job.status.value
    for name in ("createdAt", "startedAt", "finishedAt"):
        data[name] = _toIso(getattr(job, name))
    return data


def _sourceFile(data: dict) -> SourceFile:
    values = _known(SourceFile, data)
    values["folderPath"] = tuple(values.get("folderPath") or ())  # JSON guarda la tupla como lista
    values["kind"] = SourceKind(values.get("kind") or SourceKind.SHAREPOINT.value)  # trabajos previos: SharePoint
    return SourceFile(**values)


def _known(cls, values: dict) -> dict:
    """Ignora los campos que el modelo actual no reconoce, para tolerar bases creadas con otra versión."""
    names = {item.name for item in fields(cls)}
    return {key: value for key, value in values.items() if key in names}


def jobFromDict(data: dict) -> PublicationJob:
    requestData = _known(PublicationRequest, data["request"])
    requestData["reference"] = FileReference(**requestData["reference"])
    return PublicationJob(
        **{
            **_known(PublicationJob, data),
            "status": JobStatus(data["status"]),
            "request": PublicationRequest(**requestData),
            "sourceFile": _sourceFile(data["sourceFile"]),
            "createdAt": _fromIso(data["createdAt"]),
            "startedAt": _fromIso(data.get("startedAt")),
            "finishedAt": _fromIso(data.get("finishedAt")),
        }
    )


class SqliteJobStore(IJobStore):
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._writeLock = threading.Lock()
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        """Conexión corta por operación: confirma al terminar y siempre se cierra (seguro entre hilos)."""
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def add(self, job: PublicationJob) -> None:
        with self._writeLock, self._connect() as connection:
            connection.execute(
                "INSERT INTO jobs (jobId, status, itemId, contentTag, fileName, createdAt, finishedAt, payload) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                self._row(job),
            )

    def update(self, job: PublicationJob) -> None:
        jobId, status, itemId, contentTag, fileName, createdAt, finishedAt, payload = self._row(job)
        with self._writeLock, self._connect() as connection:
            connection.execute(
                "UPDATE jobs SET status = ?, finishedAt = ?, payload = ? WHERE jobId = ?",
                (status, finishedAt, payload, jobId),
            )

    def get(self, jobId: str) -> PublicationJob | None:
        with self._connect() as connection:
            row = connection.execute("SELECT payload FROM jobs WHERE jobId = ?", (jobId,)).fetchone()
        return jobFromDict(json.loads(row["payload"])) if row else None

    def findActive(self, itemId: str, contentTag: str) -> PublicationJob | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM jobs WHERE itemId = ? AND contentTag = ? AND status IN (?, ?)",
                (itemId, contentTag, *ACTIVE_STATUSES),
            ).fetchone()
        return jobFromDict(json.loads(row["payload"])) if row else None

    def listRecent(self, limit: int = 50, status: JobStatus | None = None) -> list[PublicationJob]:
        query, params = "SELECT payload FROM jobs", []
        if status is not None:
            query += " WHERE status = ?"
            params.append(status.value)
        query += " ORDER BY createdAt DESC LIMIT ?"
        params.append(max(1, min(limit, 500)))
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [jobFromDict(json.loads(row["payload"])) for row in rows]

    def listUnfinished(self) -> list[PublicationJob]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM jobs WHERE status IN (?, ?) ORDER BY createdAt", ACTIVE_STATUSES,
            ).fetchall()
        return [jobFromDict(json.loads(row["payload"])) for row in rows]

    def countByStatus(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute("SELECT status, COUNT(*) AS total FROM jobs GROUP BY status").fetchall()
        return {row["status"]: row["total"] for row in rows}

    def purgeFinishedOlderThan(self, days: int) -> int:
        limit = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._writeLock, self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM jobs WHERE status NOT IN (?, ?) AND createdAt < ?", (*ACTIVE_STATUSES, limit),
            )
            return cursor.rowcount

    @staticmethod
    def _row(job: PublicationJob) -> tuple:
        return (
            job.jobId, job.status.value, job.sourceFile.itemId, job.sourceFile.contentTag, job.sourceFile.fileName,
            _toIso(job.createdAt), _toIso(job.finishedAt), json.dumps(jobToDict(job), ensure_ascii=False),
        )
