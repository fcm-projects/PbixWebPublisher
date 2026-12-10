"""Aviso opcional al terminar un trabajo: POST a la callbackUrl indicada en la solicitud.

Pensado para un flujo de Power Automate con el desencadenador «Cuando se recibe una solicitud HTTP».
Solo se llama a hosts HTTPS de una lista permitida (evita que la API sea usada para llamar
a direcciones arbitrarias de la red interna).
"""
from __future__ import annotations

import fnmatch
import logging
import time
from urllib.parse import urlparse

import requests

from ...domain.models import PublicationJob
from ...domain.ports import IJobObserver


def isAllowedCallback(url: str | None, allowedHosts: list[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(fnmatch.fnmatch(host, pattern.lower()) for pattern in allowedHosts)


class CallbackNotifier(IJobObserver):
    def __init__(self, allowedHosts: list[str], jobSerializer, maxAttempts: int = 3,
                 session: requests.Session | None = None, logger: logging.Logger | None = None) -> None:
        self.allowedHosts = allowedHosts
        self.jobSerializer = jobSerializer
        self.maxAttempts = maxAttempts
        self.session = session or requests.Session()
        self.logger = logger or logging.getLogger(__name__)

    def onJobFinished(self, job: PublicationJob) -> None:
        url = job.request.callbackUrl
        if not url:
            return
        if not isAllowedCallback(url, self.allowedHosts):
            self.logger.warning("Trabajo %s: callback omitido, host no permitido (%s).", job.jobId, urlparse(url).hostname)
            return
        payload = self.jobSerializer(job)
        for attempt in range(1, self.maxAttempts + 1):
            try:
                response = self.session.post(url, json=payload, timeout=30)
                if response.status_code < 500:
                    return
            except requests.RequestException:
                if attempt == self.maxAttempts:
                    raise
            time.sleep(2 ** attempt)
