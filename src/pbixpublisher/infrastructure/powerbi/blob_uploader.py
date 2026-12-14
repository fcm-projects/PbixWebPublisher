"""Carga por bloques a una URL SAS de Azure Blob (Put Block + Put Block List).

Modo carpeta compartida, .pbix de 1 GB o más: Power BI entrega una ubicación temporal de carga
(createTemporaryUploadLocation), el archivo se sube por bloques y luego Power BI lo importa desde esa URL.

Igual que el portal de Power BI al cargar un archivo local (verificado con una captura de red del portal):
bloques de 2 MB enviados de a 20 en paralelo y, al final, la lista de bloques en orden. Un solo envío secuencial
queda limitado por la latencia de cada petición; en paralelo se aprovecha el ancho de banda disponible.
"""
from __future__ import annotations

import base64
import threading
import time
from concurrent.futures import FIRST_COMPLETED, FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import quote

import requests

from ..http.authorized_http_client import RETRY_STATUS_CODES, ExternalApiError

BLOB_API_VERSION = "2021-08-06"
DEFAULT_BLOCK_SIZE = 2 * 1024 * 1024    # como el portal
DEFAULT_PARALLEL_BLOCKS = 20            # como el portal


class BlobBlockUploader:
    def __init__(self, blockSizeBytes: int = DEFAULT_BLOCK_SIZE, parallelBlocks: int = DEFAULT_PARALLEL_BLOCKS,
                 maxRetries: int = 4, timeoutSeconds: int = 600, session: requests.Session | None = None) -> None:
        self.blockSizeBytes = blockSizeBytes
        self.parallelBlocks = max(1, parallelBlocks)
        self.maxRetries = maxRetries
        self.timeoutSeconds = timeoutSeconds
        self._injectedSession = session
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        """Una sesión por hilo: requests.Session no garantiza ser segura entre hilos."""
        if self._injectedSession is not None:
            return self._injectedSession
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = requests.Session()
        return session

    def upload(self, sasUrl: str, filePath: str | Path) -> int:
        """Sube el archivo en bloques paralelos y devuelve la cantidad de bloques enviados.

        Se leen del disco como máximo dos tandas de bloques por adelantado, para no cargar el archivo en memoria
        (con los valores por omisión, unos 80 MB). Si un bloque falla tras sus reintentos, se detiene la subida."""
        separator = "&" if "?" in sasUrl else "?"
        blockIds: list[str] = []
        inFlight: set[Future] = set()
        with open(filePath, "rb") as source, ThreadPoolExecutor(self.parallelBlocks, thread_name_prefix="blob") as pool:
            while True:
                chunk = source.read(self.blockSizeBytes)
                if not chunk:
                    break
                blockId = base64.b64encode(f"{len(blockIds):08d}".encode("ascii")).decode("ascii")
                blockIds.append(blockId)
                url = f"{sasUrl}{separator}comp=block&blockid={quote(blockId, safe='')}"
                inFlight.add(pool.submit(self._put, url, chunk, {}))
                if len(inFlight) >= self.parallelBlocks * 2:
                    done, inFlight = wait(inFlight, return_when=FIRST_COMPLETED)  # libera espacio apenas termina uno
                    self._raiseFirstError(done, inFlight)
            done, pending = wait(inFlight, return_when=FIRST_EXCEPTION)
            self._raiseFirstError(done, pending)
        blockList = "".join(f"<Latest>{blockId}</Latest>" for blockId in blockIds)
        body = f'<?xml version="1.0" encoding="utf-8"?><BlockList>{blockList}</BlockList>'.encode("utf-8")
        self._put(f"{sasUrl}{separator}comp=blocklist", body, {"Content-Type": "application/xml"})
        return len(blockIds)

    @staticmethod
    def _raiseFirstError(done: set[Future], pending: set[Future]) -> None:
        for future in done:
            if future.exception() is not None:
                for other in pending:
                    other.cancel()
                raise future.exception()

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
