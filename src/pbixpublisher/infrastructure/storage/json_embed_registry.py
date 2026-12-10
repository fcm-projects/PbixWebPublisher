"""Registro de enlaces públicos en un archivo JSON (luego: lista de SharePoint)."""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path

from ...domain.models import PublicEmbedLink, PublishedReport
from ...domain.ports import IEmbedRegistry


class JsonFileEmbedRegistry(IEmbedRegistry):
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def findByReportId(self, reportId: str) -> PublicEmbedLink | None:
        with self._lock:
            entry = self._load().get(reportId.lower())
        if entry is None:
            return None
        return PublicEmbedLink(
            reportId=entry["reportId"],
            url=entry["url"],
            iframeHtml=entry["iframeHtml"],
            createdAt=datetime.fromisoformat(entry["createdAt"]),
        )

    def save(self, report: PublishedReport, link: PublicEmbedLink) -> None:
        with self._lock:
            self._save(report, link)

    def _save(self, report: PublishedReport, link: PublicEmbedLink) -> None:
        data = self._load()
        data[report.reportId.lower()] = {
            "reportId": report.reportId,
            "reportName": report.reportName,
            "workspaceId": report.workspaceId,
            "url": link.url,
            "iframeHtml": link.iframeHtml,
            "createdAt": link.createdAt.isoformat(timespec="seconds"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporaryPath = self.path.with_suffix(".tmp")
        temporaryPath.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporaryPath, self.path)  # escritura atómica

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))
