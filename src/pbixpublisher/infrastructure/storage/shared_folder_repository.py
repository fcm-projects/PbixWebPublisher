"""Carpeta compartida del servidor (modo carpeta compartida).

Los usuarios copian sus .pbix en la carpeta compartida con la misma estructura que la biblioteca de SharePoint:
<carpeta>\\<Área>\\[subcarpetas\\]Archivo.pbix. La API recibe la ruta relativa y el servicio sube el archivo a
Power BI sin descargarlo de ningún lado. Quién puede escribir en la carpeta lo define TI en sus permisos de red;
el servicio solo necesita leer y mover archivos.

Al publicar con éxito, el archivo pasa a la carpeta Papelera (misma estructura de carpetas, nombre con el prefijo
del momento añomesdiahoraminutosegundo_), de donde se restaura copiándolo de vuelta; la Papelera se vacía sola
pasados los días de retención. No se usa la papelera de Windows: sería la de la cuenta del servicio (otros usuarios
no la ven) y Windows borra sin aviso los archivos más grandes que su capacidad.

Reglas de seguridad de la ruta: solo rutas relativas, sin unidades (C:), sin «..», sin flujos alternativos (:)
y siempre dentro de la carpeta configurada, incluso si hay accesos directos o enlaces simbólicos.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from ...domain.errors import ConfigurationError, ImportFailedError, InvalidRequestError, SourceNotFoundError
from ...domain.models import SourceFile, SourceKind
from ...domain.ports import ISharedFolderRepository

logger = logging.getLogger(__name__)

PENDING_CONTENT_TAG = "shared-folder"   # un solo trabajo activo por ruta, aunque la copia siga en curso
INVALID_PART_CHARACTERS = set('<>"|?*:')
DRIVE_PATTERN = re.compile(r"^[A-Za-z]:")
STABLE_SECONDS = 10                     # el archivo no debe cambiar durante este tiempo para considerarlo copiado
COPY_TIMEOUT_SECONDS = 3600             # espera máxima a que termine la copia
TRASH_FOLDER = "Papelera"               # carpeta de los archivos ya publicados, dentro de la carpeta compartida
TRASH_RETENTION_DAYS = 90
TRASH_STAMP_FORMAT = "%Y%m%d%H%M%S"
TRASH_STAMP_PATTERN = re.compile(r"^(\d{14})_")


def isOpenByAnotherProcess(path: Path) -> bool:
    """En Windows, True si otro proceso (p. ej. la copia en curso) mantiene el archivo abierto.

    Se intenta abrirlo en modo exclusivo, solo lectura y sin modificarlo; un error de uso compartido indica que
    la copia no terminó. Windows reserva el tamaño final al empezar a copiar, por eso no basta con mirar el tamaño.
    En otros sistemas devuelve False (las pruebas se basan solo en el tamaño y la fecha)."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    genericRead, noSharing, openExisting, normal = 0x80000000, 0, 3, 0x80
    handle = kernel32.CreateFileW(str(path), genericRead, noSharing, None, openExisting, normal, None)
    if handle == wintypes.HANDLE(-1).value:
        sharingViolation, lockViolation = 32, 33
        return ctypes.get_last_error() in (sharingViolation, lockViolation)
    kernel32.CloseHandle(handle)
    return False


class SharedFolderRepository(ISharedFolderRepository):
    def __init__(self, rootPath: str | Path, deleteAfterPublish: bool = True,
                 trashRetentionDays: int = TRASH_RETENTION_DAYS,
                 stableSeconds: float = STABLE_SECONDS, copyTimeoutSeconds: float = COPY_TIMEOUT_SECONDS,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time,
                 isOpen: Callable[[Path], bool] = isOpenByAnotherProcess,
                 now: Callable[[], datetime] = datetime.now) -> None:
        self.rootPath = Path(rootPath)
        self.deleteAfterPublish = deleteAfterPublish
        self.trashRetentionDays = trashRetentionDays
        self.now = now
        self.stableSeconds = stableSeconds
        self.copyTimeoutSeconds = copyTimeoutSeconds
        self.sleep = sleep
        self.clock = clock
        self.isOpen = isOpen

    # ---------------------------------------------------------------- resolver

    def resolve(self, relativePath: str) -> SourceFile:
        parts = self._safeParts(relativePath)
        if parts[0].casefold() == TRASH_FOLDER.casefold():
            raise InvalidRequestError(
                f"'{relativePath}' está en la {TRASH_FOLDER} (archivos ya publicados). Para volver a publicarlo, "
                "cópielo a la carpeta de su área y quite el prefijo de fecha del nombre."
            )
        root = self._root()
        try:
            resolved = root.joinpath(*parts).resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError):
            raise SourceNotFoundError(f"No existe '{'/'.join(parts)}' en la carpeta compartida.") from None
        try:
            relative = resolved.relative_to(root)
        except ValueError:
            raise InvalidRequestError(f"La ruta '{relativePath}' sale de la carpeta compartida.") from None
        if not resolved.is_file():
            raise InvalidRequestError(f"'{'/'.join(parts)}' no es un archivo.")
        names = relative.parts            # nombres reales (mayúsculas como están en el disco)
        stat = resolved.stat()
        return SourceFile(
            siteUrl="",
            libraryName="",
            driveId="",
            itemId="shared-folder:" + "/".join(names).casefold(),
            fileName=names[-1],
            sizeBytes=stat.st_size,
            contentTag=PENDING_CONTENT_TAG,
            webUrl="",
            areaFolder=names[0] if len(names) > 1 else None,
            folderPath=tuple(names[:-1]),
            kind=SourceKind.SHARED_FOLDER,
            localPath=str(resolved),
        )

    def _root(self) -> Path:
        try:
            root = self.rootPath.resolve(strict=True)
        except FileNotFoundError:
            raise ConfigurationError(f"La carpeta compartida '{self.rootPath}' no existe en el servidor.") from None
        if not root.is_dir():
            raise ConfigurationError(f"La carpeta compartida '{self.rootPath}' no es una carpeta.")
        return root

    @staticmethod
    def _safeParts(relativePath: str) -> list[str]:
        text = (relativePath or "").strip().replace("\\", "/")
        if not text:
            raise InvalidRequestError("Indique filePath: la ruta del archivo dentro de la carpeta compartida.")
        if text.startswith("/") or DRIVE_PATTERN.match(text):
            raise InvalidRequestError(
                f"'{relativePath}' debe ser una ruta relativa a la carpeta compartida, p. ej. 'Comercial/Ventas.pbix'."
            )
        parts = text.split("/")
        for part in parts:
            if part in ("", ".", "..") or INVALID_PART_CHARACTERS.intersection(part) or part != part.rstrip(" ."):
                raise InvalidRequestError(
                    f"La ruta '{relativePath}' no es válida: use solo carpetas y el nombre del archivo, sin '..', "
                    "unidades ni caracteres especiales."
                )
        return parts

    # ---------------------------------------------------------------- copia

    def waitUntilComplete(self, source: SourceFile) -> SourceFile:
        """Espera a que el archivo deje de cambiar y nadie lo tenga abierto (la copia terminó)."""
        path = Path(source.localPath or "")
        deadline = self.clock() + self.copyTimeoutSeconds
        previous = None
        while True:
            try:
                stat = path.stat()
            except FileNotFoundError:
                raise SourceNotFoundError(
                    f"'{source.fileName}' ya no está en la carpeta compartida (se movió o eliminó antes de publicarse)."
                ) from None
            current = (stat.st_size, stat.st_mtime_ns)
            settled = current == previous or self.clock() - stat.st_mtime >= self.stableSeconds
            if settled and stat.st_size > 0 and not self.isOpen(path):
                return replace(source, sizeBytes=stat.st_size, contentTag=f"{stat.st_size}-{stat.st_mtime_ns}")
            if self.clock() > deadline:
                raise ImportFailedError(
                    f"'{source.fileName}' siguió copiándose o abierto por otro programa durante "
                    f"{self.copyTimeoutSeconds / 60:.0f} min; vuelva a solicitar la publicación cuando termine la copia."
                )
            if previous is None:
                logger.info("Esperando a que termine la copia de '%s' en la carpeta compartida.", source.fileName)
            previous = current
            self.sleep(self.stableSeconds)

    # ---------------------------------------------------------------- liberar

    def release(self, source: SourceFile) -> None:
        """Mueve el archivo publicado a la Papelera (sharedFolder.deleteAfterPublish), salvo que alguien haya
        copiado otra versión mientras se publicaba: esa se conserva para la próxima publicación."""
        if not self.deleteAfterPublish:
            return
        path = Path(source.localPath or "")
        try:
            stat = path.stat()
        except FileNotFoundError:
            return
        if f"{stat.st_size}-{stat.st_mtime_ns}" != source.contentTag:
            logger.info("'%s' cambió en la carpeta compartida durante la publicación; se conserva.", source.fileName)
            return
        target = self._trashTarget(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)  # misma unidad: se mueve sin copiar
        logger.info("'%s' publicado; se movió a %s.", source.fileName, target.relative_to(self.rootPath.resolve()))
        self.purgeTrash()

    def _trashTarget(self, path: Path) -> Path:
        root = self.rootPath.resolve()
        relativeFolder = path.parent.relative_to(root)
        stamp = self.now().strftime(TRASH_STAMP_FORMAT)
        folder = root / TRASH_FOLDER / relativeFolder
        target = folder / f"{stamp}_{path.name}"
        counter = 2
        while target.exists():  # dos publicaciones del mismo archivo en el mismo segundo
            target = folder / f"{stamp}_{counter}_{path.name}"
            counter += 1
        return target

    def purgeTrash(self) -> int:
        """Borra de la Papelera los archivos con más días que la retención (según el prefijo de su nombre) y las
        carpetas que queden vacías. Los archivos sin prefijo de fecha no se tocan. Devuelve cuántos borró."""
        trash = self.rootPath / TRASH_FOLDER
        if not trash.is_dir():
            return 0
        limit = self.now() - timedelta(days=self.trashRetentionDays)
        removed = 0
        for path in sorted(trash.rglob("*"), key=lambda item: len(item.parts), reverse=True):
            try:
                if path.is_file():
                    match = TRASH_STAMP_PATTERN.match(path.name)
                    if match and datetime.strptime(match.group(1), TRASH_STAMP_FORMAT) < limit:
                        path.unlink()
                        removed += 1
                elif path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
            except (OSError, ValueError) as error:  # un archivo abierto o mal nombrado no detiene la limpieza
                logger.warning("No se pudo limpiar '%s' de la %s (%s).", path.name, TRASH_FOLDER, error)
        if removed:
            logger.info("Se vaciaron %d archivo(s) de la %s con más de %d días.", removed, TRASH_FOLDER,
                        self.trashRetentionDays)
        return removed
