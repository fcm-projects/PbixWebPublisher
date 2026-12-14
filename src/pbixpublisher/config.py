"""Carga de configuración. Los secretos se leen de variables de entorno, nunca del JSON."""
from __future__ import annotations

import json
import re
import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ApiAuthSettings:
    mode: str                       # "entra" | "apiKey" | "basic" | "none"
    tenantId: str | None
    audiences: list[str]
    requiredPermission: str
    allowedClientIds: list[str]
    apiKeys: list[str]
    basicUsers: dict = field(default_factory=dict)   # usuario → hash PBKDF2 (desde variable de entorno, opcional)
    basicUsersFile: Path | None = None               # archivo administrado con 'user set/remove/list'


@dataclass(frozen=True)
class ApiSettings:
    host: str
    port: int
    publicBaseUrl: str | None
    sslCertFile: Path | None
    sslKeyFile: Path | None
    enableDocs: bool
    allowedCallbackHosts: list[str]
    authentication: ApiAuthSettings
    allowedClientIps: tuple = ()        # redes permitidas (api.allowedClientIps); vacío = sin restricción
    configFile: Path | None = None      # config.json, para releer api.allowedClientIps sin reiniciar


@dataclass(frozen=True)
class JobSettings:
    databasePath: Path
    lockFile: Path
    maxParallelUploads: int
    maxParallelLargeUploads: int
    retentionDays: int


@dataclass(frozen=True)
class SharePointSettings:
    siteUrl: str
    libraryName: str
    columns: dict
    writeBack: bool
    embedRegistryListName: str | None
    historyListName: str | None
    texts: dict = field(default_factory=dict)   # textos escritos en SharePoint (ver infrastructure/sharepoint/texts.py)
    mirrorSubfolders: bool = False              # replica en Power BI las subcarpetas bajo la carpeta del área


@dataclass(frozen=True)
class SharedFolderSettings:
    """Carpeta compartida del servidor (modo carpeta compartida). Sin path, el modo queda desactivado.

    path:               carpeta local del servidor que TI comparte en la red; dentro, una carpeta por área.
    deleteAfterPublish: después de publicar con éxito, mueve el archivo a la carpeta Papelera (los fallidos se
                        conservan donde están).
    trashRetentionDays: días que se conservan los archivos en la Papelera antes de borrarse solos."""
    path: Path | None = None
    deleteAfterPublish: bool = True
    trashRetentionDays: int = 90

    @property
    def enabled(self) -> bool:
        return self.path is not None


def parseSharedFolderSettings(data: dict | None, resolve) -> SharedFolderSettings:
    data = data or {}
    unknown = sorted(set(data) - {"path", "deleteAfterPublish", "trashRetentionDays"})
    if unknown:
        raise ValueError(f"sharedFolder no reconoce: {', '.join(unknown)}.")
    path = str(data.get("path") or "").strip()
    deleteAfterPublish = data.get("deleteAfterPublish", True)
    if not isinstance(deleteAfterPublish, bool):
        raise ValueError("sharedFolder.deleteAfterPublish debe ser true o false.")
    retention = data.get("trashRetentionDays", 90)
    if isinstance(retention, bool) or not isinstance(retention, int) or not 1 <= retention <= 3650:
        raise ValueError("sharedFolder.trashRetentionDays debe ser un número entero de días entre 1 y 3650.")
    return SharedFolderSettings(path=resolve(path) if path else None, deleteAfterPublish=deleteAfterPublish,
                                trashRetentionDays=retention)


@dataclass(frozen=True)
class TuningSettings:
    """Parámetros de operación. Los valores predeterminados son los probados; cambiarlos solo si hace falta."""
    httpTimeoutSeconds: int = 600            # espera máxima de una llamada a Power BI, Graph o Fabric
    httpMaxRetries: int = 4                  # reintentos ante 429/5xx (el paso del portal usa siempre 1)
    importPollSeconds: float = 5.0           # cada cuánto se consulta el estado de una importación
    importTimeoutMinutes: int = 60           # espera máxima de una importación en Power BI
    largeFileThresholdMb: int = 1024         # desde este tamaño: carril de archivos grandes y Retry-After mayor
    retryAfterSeconds: int = 30              # Retry-After sugerido a Power Automate
    largeRetryAfterSeconds: int = 60         # Retry-After para archivos grandes
    sessionCheckCacheSeconds: int = 60       # vigencia del estado de sesiones en /health

    @property
    def largeFileThresholdBytes(self) -> int:
        return self.largeFileThresholdMb * 1024 * 1024


@dataclass(frozen=True)
class PortalAuthSettings:
    """Cliente propio para el token de la receta del portal (sesión y caché separados)."""
    clientId: str
    tokenCachePath: Path


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


@dataclass(frozen=True)
class LoggingSettings:
    """Log del servicio en archivo, con rotación por tamaño (sección logging de config.json)."""
    file: Path | None = None   # None: solo consola
    maxMb: int = 10            # tamaño de cada archivo antes de rotar
    backupCount: int = 10      # archivos anteriores que se conservan (api.log.1 … api.log.N)
    level: str = "INFO"


def parseLoggingSettings(data: dict | None, resolve) -> LoggingSettings:
    data = data or {}
    unknown = sorted(set(data) - {"file", "maxMb", "backupCount", "level"})
    if unknown:
        raise ValueError(f"logging no reconoce: {', '.join(unknown)}.")
    fileValue = data.get("file", "logs/api.log")
    try:
        maxMb, backupCount = int(data.get("maxMb", 10)), int(data.get("backupCount", 10))
    except (TypeError, ValueError):
        raise ValueError("logging.maxMb y logging.backupCount deben ser números enteros.") from None
    if not 1 <= maxMb <= 1024:
        raise ValueError("logging.maxMb debe estar entre 1 y 1024.")
    if not 1 <= backupCount <= 100:
        raise ValueError("logging.backupCount debe estar entre 1 y 100.")
    level = str(data.get("level", "INFO")).upper()
    if level not in LOG_LEVELS:
        raise ValueError(f"logging.level debe ser uno de: {', '.join(LOG_LEVELS)}.")
    return LoggingSettings(file=resolve(fileValue) if fileValue else None, maxMb=maxMb,
                           backupCount=backupCount, level=level)


@dataclass(frozen=True)
class AppSettings:
    tenantId: str
    clientId: str
    defaultWorkspaceId: str | None
    importAuthMode: str              # "delegated" | "servicePrincipal"
    clientSecret: str | None
    delegatedUsername: str | None
    tokenCachePath: Path
    registryPath: Path
    maxSizeMb: int
    allowedReportNames: list[str] | None
    publicLinksEnabled: bool
    portalRecipe: dict | None
    sharePoint: SharePointSettings
    api: ApiSettings
    jobs: JobSettings
    portalAuth: PortalAuthSettings | None = None   # None: la receta usa el registro de aplicación principal
    portalRecipeDefinition: dict | None = None     # receta tal como está en el JSON, aunque esté desactivada
    tuning: TuningSettings = field(default_factory=TuningSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)
    sharedFolder: SharedFolderSettings = field(default_factory=SharedFolderSettings)


def loadSettings(path: str | Path) -> AppSettings:
    configPath = Path(path)
    baseDir = configPath.parent
    data = json.loads(configPath.read_text(encoding="utf-8"))
    auth = data["auth"]
    storage = data.get("storage", {})
    policy = data.get("policy", {})
    recipe = data.get("portalRecipe")
    sharePointData = data["sharepoint"]
    apiData = data.get("api", {})
    apiAuth = apiData.get("authentication", {})
    jobsData = data.get("jobs", {})

    def resolve(value: str) -> Path:
        candidate = Path(value)
        return candidate if candidate.is_absolute() else (baseDir / candidate)

    centralWorkspaceId = str(data.get("workspaceId") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", centralWorkspaceId):
        raise ValueError("workspaceId es obligatorio: indique el ID del área de trabajo central de TI.")

    importAuthMode = auth.get("importAuthMode", "delegated")
    if importAuthMode not in {"delegated", "servicePrincipal"}:
        raise ValueError("auth.importAuthMode debe ser 'delegated' o 'servicePrincipal'.")

    mode = apiAuth.get("mode", "entra")
    if mode not in {"entra", "apiKey", "basic", "none"}:
        raise ValueError("api.authentication.mode debe ser 'entra', 'apiKey', 'basic' o 'none'.")
    host = apiData.get("host", "127.0.0.1")
    if mode == "none" and host not in {"127.0.0.1", "localhost"}:
        raise ValueError("api.authentication.mode 'none' solo se permite con api.host = 127.0.0.1 (pruebas locales).")
    apiKeys = os.environ.get(apiAuth.get("apiKeyEnvVar", "PBIX_PUBLISHER_API_KEYS"), "").split(",")
    from .api.ip_allowlist import parseAllowedNetworks
    from .api.security import parseBasicUsers

    basicUsers = parseBasicUsers(os.environ.get(apiAuth.get("basicUsersEnvVar", "PBIX_PUBLISHER_BASIC_USERS"), ""))
    basicUsersFile = resolve(apiAuth.get("basicUsersFile") or ".secrets/basic_users.json")

    portalAuth = None
    portalAuthData = (recipe or {}).get("auth") or {}
    if str(portalAuthData.get("clientId") or "").strip():
        from .infrastructure.auth.portal_clients import defaultPortalCachePath, resolvePortalClientId

        portalClientId = resolvePortalClientId(portalAuthData["clientId"])
        if portalClientId == str(auth["clientId"]).lower():
            raise ValueError("portalRecipe.auth.clientId coincide con auth.clientId: déjelo vacío para usar el registro principal.")
        cachePath = portalAuthData.get("tokenCachePath")
        portalAuth = PortalAuthSettings(
            clientId=portalClientId,
            tokenCachePath=resolve(cachePath) if cachePath else defaultPortalCachePath(baseDir, portalClientId),
        )

    tuningData = data.get("tuning") or {}
    defaults = TuningSettings()
    unknownTuning = sorted(set(tuningData) - set(defaults.__dataclass_fields__))
    if unknownTuning:
        raise ValueError(f"tuning no reconoce: {', '.join(unknownTuning)}.")
    tuningValues = {}
    for name, value in tuningData.items():
        number = float(value)
        if number <= 0:
            raise ValueError(f"tuning.{name} debe ser mayor que cero.")
        tuningValues[name] = number if name == "importPollSeconds" else int(number)
    tuning = TuningSettings(**tuningValues)

    textsData = sharePointData.get("texts") or {}
    from .infrastructure.sharepoint.texts import SharePointTexts

    SharePointTexts.fromDict(textsData)  # valida claves y valores al arrancar
    if recipe and (recipe.get("portalVersionSource") or {}).get("pattern"):
        if re.compile(recipe["portalVersionSource"]["pattern"]).groups != 1:
            raise ValueError("portalRecipe.portalVersionSource.pattern debe tener exactamente un grupo con la versión.")

    return AppSettings(
        tenantId=auth["tenantId"],
        clientId=auth["clientId"],
        defaultWorkspaceId=centralWorkspaceId,
        importAuthMode=importAuthMode,
        clientSecret=os.environ.get(auth.get("clientSecretEnvVar", "PBIX_PUBLISHER_CLIENT_SECRET")),
        delegatedUsername=auth.get("delegatedUsername"),
        tokenCachePath=resolve(auth.get("tokenCachePath", ".cache/principal_session.json")),
        registryPath=resolve(storage.get("registryPath", "data/embed_registry.json")),
        maxSizeMb=int(policy.get("maxSizeMb", 1024)),
        allowedReportNames=policy.get("allowedReportNames"),
        publicLinksEnabled=bool(policy.get("publicLinksEnabled", False)),
        portalRecipe=recipe if recipe and recipe.get("enabled") else None,
        sharePoint=SharePointSettings(
            siteUrl=sharePointData["siteUrl"],
            libraryName=sharePointData["libraryName"],
            columns=sharePointData.get("columns", {}),
            writeBack=bool(sharePointData.get("writeBack", True)),
            embedRegistryListName=sharePointData.get("embedRegistryListName") or None,
            historyListName=sharePointData.get("historyListName") or None,
            mirrorSubfolders=bool(sharePointData.get("mirrorSubfolders", False)),
            texts=textsData,
        ),
        api=ApiSettings(
            host=host,
            port=int(apiData.get("port", 8443)),
            publicBaseUrl=(apiData.get("publicBaseUrl") or None),
            sslCertFile=resolve(apiData["sslCertFile"]) if apiData.get("sslCertFile") else None,
            sslKeyFile=resolve(apiData["sslKeyFile"]) if apiData.get("sslKeyFile") else None,
            enableDocs=bool(apiData.get("enableDocs", True)),
            allowedCallbackHosts=apiData.get("allowedCallbackHosts", []),
            allowedClientIps=parseAllowedNetworks(apiData.get("allowedClientIps")),
            configFile=configPath.resolve(),
            authentication=ApiAuthSettings(
                mode=mode,
                tenantId=apiAuth.get("tenantId") or auth["tenantId"],
                audiences=apiAuth.get("audiences", []),
                requiredPermission=apiAuth.get("requiredPermission", "Publications.Submit"),
                allowedClientIds=apiAuth.get("allowedClientIds", []),
                apiKeys=[key for key in apiKeys if key.strip()],
                basicUsers=basicUsers,
                basicUsersFile=basicUsersFile,
            ),
        ),
        jobs=JobSettings(
            databasePath=resolve(jobsData.get("databasePath", "data/jobs.db")),
            lockFile=resolve(jobsData.get("lockFile", "data/api.lock")),
            maxParallelUploads=int(jobsData.get("maxParallelUploads", 3)),
            maxParallelLargeUploads=int(jobsData.get("maxParallelLargeUploads", 1)),
            retentionDays=int(jobsData.get("retentionDays", 90)),
        ),
        portalAuth=portalAuth,
        portalRecipeDefinition=recipe or None,
        tuning=tuning,
        logging=parseLoggingSettings(data.get("logging"), resolve),
        sharedFolder=parseSharedFolderSettings(data.get("sharedFolder"), resolve),
    )
