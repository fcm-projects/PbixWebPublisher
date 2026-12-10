"""Carga por bloques a una URL SAS de Azure Blob (Put Block + Put Block List).

Se usa para los .pbix de 1 GB o más: Power BI entrega una ubicación temporal de carga
(createTemporaryUploadLocation) y luego importa desde esa URL.
"""
from __future__ import annotations

import base64
import threading
import time
from pathlib import Path
from urllib.parse import quote

import requests

from ..http.authorized_http_client import RETRY_STATUS_CODES, ExternalApiError

BLOB_API_VERSION = "2021-08-06"
DEFAULT_BLOCK_SIZE = 64 * 1024 * 1024


class BlobBlockUploader:
    def __init__(self, blockSizeBytes: int = DEFAULT_BLOCK_SIZE, maxRetries: int = 4,
                 timeoutSeconds: int = 600, session: requests.Session | None = None) -> None:
        self.blockSizeBytes = blockSizeBytes
        self.maxRetries = maxRetries
        self.timeoutSeconds = timeoutSeconds
        self._injectedSession = session
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        if self._injectedSession is not None:
            return self._injectedSession
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = requests.Session()
        return session

    def upload(self, sasUrl: str, filePath: str | Path) -> int:
        """Sube el archivo y devuelve la cantidad de bloques enviados."""
        separator = "&" if "?" in sasUrl else "?"
        blockIds: list[str] = []
        with open(filePath, "rb") as source:
            while True:
                chunk = source.read(self.blockSizeBytes)
                if not chunk:
                    break
                blockId = base64.b64encode(f"{len(blockIds):08d}".encode("ascii")).decode("ascii")
                self._put(f"{sasUrl}{separator}comp=block&blockid={quote(blockId, safe='')}", chunk, {})
                blockIds.append(blockId)
        blockList = "".join(f"<Latest>{blockId}</Latest>" for blockId in blockIds)
        body = f'<?xml version="1.0" encoding="utf-8"?><BlockList>{blockList}</BlockList>'.encode("utf-8")
        self._put(f"{sasUrl}{separator}comp=blocklist", body, {"Content-Type": "application/xml"})
        return len(blockIds)

    def _put(self, url: str, data: bytes, headers: dict[str, str]) -> None:
        # La URL SAS ya autoriza la operación: no se envía token Bearer.
        mergedHeaders = {"x-ms-version": BLOB_API_VERSION, **headers}
        for attempt in range(self.maxRetries + 1):
            try:
                response = self.session.put(url, data=data, headers=mergedHeaders, timeout=self.timeoutSeconds)
            except requests.ConnectionError:
                if attempt >= self.maxRetries:
                    raise
                time.sleep(min(2.0 ** attempt * 2, 60.0))
                continue
            if response.status_code in RETRY_STATUS_CODES and attempt < self.maxRetries:
                time.sleep(min(2.0 ** attempt * 2, 60.0))
                continue
            if response.ok:
                return
            safeUrl = url.split("?", 1)[0]  # no registrar la firma SAS
            raise ExternalApiError("PUT", safeUrl, response.status_code, response.text[:1000],
                                   response.headers.get("x-ms-request-id", ""))
