"""Punto de entrada y raíz de composición: el único lugar donde se conectan las capas."""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .config import AppSettings, loadSettings
from .domain.errors import PublisherError
from .domain.models import FileReference
from .domain.policies import PublicationPolicy

POWER_BI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
EXIT_ALREADY_RUNNING = 3
EXIT_PORTAL_REJECTED = 4


class Container:
    """Construye y comparte las dependencias según la configuración."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self._cache: dict[str, object] = {}

    def _once(self, key: str, factory):
        if key not in self._cache:
            self._cache[key] = factory()
        return self._cache[key]

    # ---------------------------------------------------------------- auth

    def delegatedProvider(self, scope: str = POWER_BI_SCOPE):
        """Una sola sesión delegada (un caché) compartida por todos los recursos."""
        from .infrastructure.auth.token_providers import DelegatedUserTokenProvider

        def build():
            if not self.settings.delegatedUsername:
                raise PublisherError("Configure auth.delegatedUsername (cuenta de servicio).")
            return DelegatedUserTokenProvider(
                self.settings.tenantId, self.settings.clientId, self.settings.delegatedUsername,
                self.settings.tokenCachePath, scopes=(POWER_BI_SCOPE,),
            )

        base = self._once("delegated", build)
        return base if scope == POWER_BI_SCOPE else self._once(f"delegated:{scope}", lambda: base.withScopes(scope))

    def portalProvider(self):
        """Token para la receta del portal. Con portalRecipe.auth usa un cliente propio (sesión y caché
        separados, comando 'login --portal'); sin él, la sesión del registro de aplicación principal."""
        portalAuth = self.settings.portalAuth
        if portalAuth is None:
            return self.delegatedProvider()
        from .infrastructure.auth.token_providers import DelegatedUserTokenProvider

        def build():
            if not self.settings.delegatedUsername:
                raise PublisherError("Configure auth.delegatedUsername (cuenta de servicio).")
            return DelegatedUserTokenProvider(
                self.settings.tenantId, portalAuth.clientId, self.settings.delegatedUsername,
                portalAuth.tokenCachePath, scopes=(POWER_BI_SCOPE,), loginCommand="login --portal",
            )

        return self._once("portalProvider", build)

    def appProvider(self, scope: str = POWER_BI_SCOPE):
        """Proveedor según auth.importAuthMode (para Power BI Imports y Microsoft Graph)."""
        from .infrastructure.auth.token_providers import ServicePrincipalTokenProvider

        if self.settings.importAuthMode == "delegated":
            return self.delegatedProvider(scope)
        return self._once(f"sp:{scope}", lambda: ServicePrincipalTokenProvider(
            self.settings.tenantId, self.settings.clientId, self.settings.clientSecret or "", scopes=(scope,)))

    # ---------------------------------------------------------- sharepoint

    def graphClient(self):
        from .infrastructure.http.authorized_http_client import AuthorizedHttpClient
        from .infrastructure.sharepoint.sharepoint_site import GRAPH_BASE_URL, GRAPH_SCOPE

        tuning = self.settings.tuning
        return self._once("graph", lambda: AuthorizedHttpClient(
            self.appProvider(GRAPH_SCOPE), GRAPH_BASE_URL, tuning.httpMaxRetries, tuning.httpTimeoutSeconds))

    def folderService(self):
        from .infrastructure.fabric.folder_service import FABRIC_BASE_URL, FABRIC_SCOPE, FabricWorkspaceFolderService
        from .infrastructure.http.authorized_http_client import AuthorizedHttpClient

        return self._once("folders", lambda: FabricWorkspaceFolderService(
            AuthorizedHttpClient(self.appProvider(FABRIC_SCOPE), FABRIC_BASE_URL,
                                 self.settings.tuning.httpMaxRetries, self.settings.tuning.httpTimeoutSeconds)))

    def columns(self):
        from .infrastructure.sharepoint.columns import LibraryColumns

        return LibraryColumns.fromDict(self.settings.sharePoint.columns)

    def fileRepository(self):
        from .infrastructure.sharepoint.file_repository import SharePointFileRepository

        sharePoint = self.settings.sharePoint
        return self._once("files", lambda: SharePointFileRepository(
            self.graphClient(), sharePoint.siteUrl, sharePoint.libraryName, self.columns()))

    def embedRegistry(self):
        sharePoint = self.settings.sharePoint
        if sharePoint.embedRegistryListName:
            from .infrastructure.sharepoint.list_embed_registry import SharePointListEmbedRegistry

            site = self.fileRepository().site()
            return SharePointListEmbedRegistry(self.graphClient(), site, sharePoint.embedRegistryListName)
        from .infrastructure.storage.json_embed_registry import JsonFileEmbedRegistry

        return JsonFileEmbedRegistry(self.settings.registryPath)

    # ------------------------------------------------------------ power bi

    def policy(self) -> PublicationPolicy:
        return self._once("policy", lambda: PublicationPolicy(
            maxSizeBytes=self.settings.maxSizeMb * 1024 * 1024,
            allowedReportNames=self.settings.allowedReportNames,
            publicLinksEnabled=self.settings.publicLinksEnabled,
            largeFileThresholdBytes=self.settings.tuning.largeFileThresholdBytes,
        ))

    def reportPublisher(self):
        from .infrastructure.powerbi.http_client import PowerBiHttpClient
        from .infrastructure.powerbi.sharepoint_import_publisher import SharePointImportPublisher

        tuning = self.settings.tuning
        return self._once("reportPublisher", lambda: SharePointImportPublisher(
            # Un solo reintento a propósito: repetir el registro del informe podría duplicarlo.
            PowerBiHttpClient(self.portalProvider(), maxRetries=1, timeoutSeconds=tuning.httpTimeoutSeconds),
            PowerBiHttpClient(self.appProvider(), maxRetries=tuning.httpMaxRetries, timeoutSeconds=tuning.httpTimeoutSeconds),
            pollIntervalSeconds=tuning.importPollSeconds, timeoutSeconds=tuning.importTimeoutMinutes * 60,
        ))

    def uploadPublisher(self):
        """Modo carpeta compartida: sube el archivo y reemplaza el informe si ya existe."""
        from .infrastructure.powerbi.http_client import PowerBiHttpClient
        from .infrastructure.powerbi.upload_publisher import FileUploadPublisher

        if not self.settings.sharedFolder.enabled:
            return None
        tuning = self.settings.tuning
        return self._once("uploadPublisher", lambda: FileUploadPublisher(
            PowerBiHttpClient(self.appProvider(), maxRetries=tuning.httpMaxRetries, timeoutSeconds=tuning.httpTimeoutSeconds),
            # Un solo reintento: repetir una subida grande cuesta minutos (reemplazar dos veces no duplica).
            PowerBiHttpClient(self.appProvider(), maxRetries=1, timeoutSeconds=tuning.httpTimeoutSeconds),
            clusterUrl=self.reportPublisher().clusterUrl,
            pollIntervalSeconds=tuning.importPollSeconds, timeoutSeconds=tuning.importTimeoutMinutes * 60,
            largeFileThresholdBytes=tuning.largeFileThresholdBytes,
        ))

    def sharedFolderRepository(self):
        from .infrastructure.storage.shared_folder_repository import SharedFolderRepository

        shared = self.settings.sharedFolder
        if not shared.enabled:
            return None
        return self._once("sharedFolder", lambda: SharedFolderRepository(
            shared.path, shared.deleteAfterPublish, shared.trashRetentionDays))

    def publishUseCase(self):
        from .application.publish_report import PublishReportUseCase

        return self._once("publish", lambda: PublishReportUseCase(
            publisher=self.reportPublisher(),
            registry=self.embedRegistry(),
            policy=self.policy(),
            defaultWorkspaceId=self.settings.defaultWorkspaceId,
            folderService=self.folderService(),
            mirrorSubfolders=self.settings.sharePoint.mirrorSubfolders,
            uploadPublisher=self.uploadPublisher(),
        ))

    def embedService(self):
        from .infrastructure.powerbi.http_client import PowerBiHttpClient
        from .infrastructure.powerbi.portal_embed_service import PortalEmbedRecipe, PortalPublicEmbedService

        if self.settings.portalRecipe is None:
            return None
        return self._once("embedService", lambda: PortalPublicEmbedService(
            # Un solo reintento a propósito: repetir la creación podría generar dos códigos.
            PowerBiHttpClient(self.portalProvider(), maxRetries=1, timeoutSeconds=self.settings.tuning.httpTimeoutSeconds),
            PortalEmbedRecipe.fromDict(self.settings.portalRecipe, self.settings.tenantId),
        ))

    def publicLinkUseCase(self):
        from .application.create_public_link import CreatePublicLinkUseCase

        return self._once("publicLink", lambda: CreatePublicLinkUseCase(
            repository=self.fileRepository(),
            publisher=self.reportPublisher(),
            registry=self.embedRegistry(),
            policy=self.policy(),
            defaultWorkspaceId=self.settings.defaultWorkspaceId,
            embedService=self.embedService(),
            observers=[self.writeBackObserver()] if self.settings.sharePoint.writeBack else [],
        ))

    def writeBackObserver(self):
        from .infrastructure.sharepoint.write_back_observer import SharePointWriteBackObserver

        return self._once("writeBack", lambda: SharePointWriteBackObserver(
            self.graphClient(), self.columns(), texts=self.texts()))

    def texts(self):
        from .infrastructure.sharepoint.texts import SharePointTexts

        return self._once("texts", lambda: SharePointTexts.fromDict(self.settings.sharePoint.texts))

    # ---------------------------------------------------------------- jobs

    def jobStore(self):
        from .infrastructure.storage.sqlite_job_store import SqliteJobStore

        return self._once("jobStore", lambda: SqliteJobStore(self.settings.jobs.databasePath))

    def observers(self) -> list:
        from .api.schemas import toJobModel
        from .infrastructure.notifications.callback_notifier import CallbackNotifier
        from .infrastructure.sharepoint.publication_history import SharePointPublicationHistory

        observers: list = []
        sharePoint = self.settings.sharePoint
        if sharePoint.writeBack:
            observers.append(self.writeBackObserver())
        if sharePoint.historyListName:
            observers.append(SharePointPublicationHistory(
                self.graphClient(), self.fileRepository().site(), sharePoint.historyListName, texts=self.texts()))
        if self.settings.api.allowedCallbackHosts:
            observers.append(CallbackNotifier(
                self.settings.api.allowedCallbackHosts,
                lambda job: toJobModel(job, baseUrl=self.settings.api.publicBaseUrl or "").model_dump(mode="json"),
            ))
        return observers

    def dispatcher(self):
        from .application.jobs import JobDispatcher, ProcessPublicationJobUseCase

        def build():
            process = ProcessPublicationJobUseCase(
                self.jobStore(), self.fileRepository(), self.publishUseCase(), self.observers(),
                sharedFolder=self.sharedFolderRepository(),
            )
            return JobDispatcher(process, self.policy(), self.settings.jobs.maxParallelUploads,
                                 self.settings.jobs.maxParallelLargeUploads)

        return self._once("dispatcher", build)

    def submitUseCase(self):
        from .application.jobs import SubmitPublicationUseCase

        return self._once("submit", lambda: SubmitPublicationUseCase(
            self.fileRepository(), self.jobStore(), self.policy(), self.dispatcher(),
            self.settings.defaultWorkspaceId, sharedFolder=self.sharedFolderRepository()))

    # ----------------------------------------------------------------- api

    def authenticator(self):
        from .api.security import ApiKeyAuthenticator, BasicAuthenticator, EntraTokenAuthenticator, NoAuthenticator

        settings = self.settings.api.authentication
        if settings.mode == "entra":
            if not settings.audiences:
                raise PublisherError("Configure api.authentication.audiences (p. ej. api://pbixwebpublisher).")
            return EntraTokenAuthenticator(settings.tenantId, settings.audiences, settings.requiredPermission,
                                           settings.allowedClientIds)
        if settings.mode == "apiKey":
            return ApiKeyAuthenticator(settings.apiKeys)
        if settings.mode == "basic":
            from .infrastructure.auth.basic_user_store import ReloadingUserProvider

            provider = ReloadingUserProvider(self.basicUserStore(), settings.basicUsers)
            if not provider():
                raise PublisherError(
                    "No hay usuarios Basic. Cree el del conector con: "
                    "python -m pbixpublisher --config config.json user set --user conector-powerautomate --generate")
            return BasicAuthenticator(provider)
        logging.getLogger("pbixpublisher").warning("API sin autenticación: solo para pruebas locales.")
        return NoAuthenticator()

    def basicUserStore(self):
        from .infrastructure.auth.basic_user_store import BasicUserStore

        return BasicUserStore(self.settings.api.authentication.basicUsersFile)

    def sessionMonitor(self):
        """Sesiones que usa la API: la principal y, si es distinta y se usa, la del portal."""
        from .infrastructure.auth.session_monitor import SessionCheck, SessionMonitor

        def build():
            settings = self.settings
            delegated = settings.importAuthMode == "delegated"
            checks = [SessionCheck(
                "principal",
                "SharePoint, Fabric y API de Power BI (" + ("cuenta de servicio" if delegated else "entidad de servicio") + ")",
                self.appProvider(POWER_BI_SCOPE),
                "login" if delegated else None,
            )]
            portalInUse = settings.portalRecipe is not None and settings.publicLinksEnabled
            if portalInUse and (settings.portalAuth is not None or not delegated):
                checks.append(SessionCheck(
                    "portal", "Publicación desde SharePoint y enlaces públicos (portal)", self.portalProvider(),
                    "login --portal" if settings.portalAuth is not None else "login",
                ))
            return SessionMonitor(checks, cacheSeconds=settings.tuning.sessionCheckCacheSeconds)

        return self._once("sessionMonitor", build)

    def app(self):
        from .api.app import ApiServices, createApp

        jobStore, dispatcher = self.jobStore(), self.dispatcher()

        def onStartup():
            from .infrastructure.runtime.log_redaction import installRedactingFilter

            installRedactingFilter()   # uvicorn ya configuró sus manejadores de log
            purged = jobStore.purgeFinishedOlderThan(self.settings.jobs.retentionDays)
            if purged:
                logging.getLogger("pbixpublisher").info("Se depuraron %d trabajo(s) antiguos.", purged)
            dispatcher.recover(jobStore)
            sharedFolder = self.sharedFolderRepository()
            if sharedFolder is not None:
                try:
                    sharedFolder.purgeTrash()
                except Exception as error:  # la limpieza nunca debe impedir que la API arranque
                    logging.getLogger("pbixpublisher").warning("No se pudo vaciar la Papelera: %s", error)

        services = ApiServices(
            submitUseCase=self.submitUseCase(), jobStore=jobStore, dispatcher=dispatcher,
            authenticator=self.authenticator(), version=__version__,
            publicBaseUrl=self.settings.api.publicBaseUrl,
            onStartup=onStartup, onShutdown=lambda: dispatcher.shutdown(wait=False),
            retryAfterSeconds=self.settings.tuning.retryAfterSeconds,
            largeRetryAfterSeconds=self.settings.tuning.largeRetryAfterSeconds,
            largeFileThresholdBytes=self.settings.tuning.largeFileThresholdBytes,
            publicLinkUseCase=self.publicLinkUseCase(), embedRegistry=self.embedRegistry(),
            sessionMonitor=self.sessionMonitor(),
            clientAllowlist=self.clientAllowlist(),
        )
        from .api.docs_portal import buildSiteProfile

        docsProfile = buildSiteProfile(self.settings.sharePoint.libraryName)
        return createApp(services, enableDocs=self.settings.api.enableDocs, docsProfile=docsProfile)

    def clientAllowlist(self):
        """Filtro de IP de origen (api.allowedClientIps), releído cuando cambia config.json."""
        from .api.ip_allowlist import IpAllowlist, LocalAddresses, ReloadingIpAllowlist

        api = self.settings.api
        logger = logging.getLogger("pbixpublisher")
        localAddresses = LocalAddresses()
        if api.configFile is None:
            fixed = IpAllowlist(api.allowedClientIps, localAddresses)
            return lambda: fixed
        provider = ReloadingIpAllowlist(api.configFile, api.allowedClientIps, localAddresses=localAddresses)
        current = provider()
        if current.enabled:
            logger.info("Filtro de IP activo: %s.", current.describe())
            logger.info("IP del propio servidor (siempre permitidas): %s.", localAddresses.describe())
        elif api.host not in ("127.0.0.1", "localhost", "::1"):
            logger.warning("La API escucha en %s sin filtro de IP: limite el acceso con api.allowedClientIps "
                           "y con el Firewall de Windows.", api.host)
        return provider


def runCheckConfig(container: Container, configPath: str) -> int:
    """Resumen para verificar el despliegue: no muestra secretos, solo si existen."""
    settings = container.settings
    api, auth = settings.api, settings.api.authentication
    sessions = {"principal": settings.tokenCachePath.exists()}
    if settings.portalAuth is not None:
        sessions["portal"] = settings.portalAuth.tokenCachePath.exists()
    basicUsers = None
    if auth.mode == "basic":
        basicUsers = len({**auth.basicUsers, **container.basicUserStore().hashes()})
    printJson({
        "valid": True,
        "version": __version__,
        "configFile": str(Path(configPath).resolve()),
        "api": {"url": f"{'https' if api.sslCertFile else 'http'}://{api.host}:{api.port}",
                "authentication": auth.mode, "basicUsers": basicUsers,
                "allowedClientIps": len(api.allowedClientIps)},
        "logging": {"file": str(settings.logging.file) if settings.logging.file else None,
                    "maxMb": settings.logging.maxMb, "backupCount": settings.logging.backupCount,
                    "level": settings.logging.level},
        "sessionFiles": sessions,
        "publicLinks": {"enabled": settings.publicLinksEnabled, "portalRecipe": settings.portalRecipe is not None},
        "mirrorSubfolders": settings.sharePoint.mirrorSubfolders,
        "sharedFolder": {"enabled": settings.sharedFolder.enabled,
                         "path": str(settings.sharedFolder.path) if settings.sharedFolder.path else None,
                         "exists": settings.sharedFolder.path.is_dir() if settings.sharedFolder.path else None,
                         "deleteAfterPublish": settings.sharedFolder.deleteAfterPublish,
                         "trashRetentionDays": settings.sharedFolder.trashRetentionDays},
    })
    return 0


def runUserCommand(container: Container, args) -> int:
    import getpass

    from .infrastructure.auth.basic_user_store import generatePassword

    store = container.basicUserStore()
    try:
        if args.userCommand == "list":
            printJson({"file": str(store.path), "users": store.describe()})
            return 0
        if args.userCommand == "remove":
            if not store.removeUser(args.user):
                raise PublisherError(f"No existe el usuario '{args.user}'.")
            print(f"Usuario '{args.user}' eliminado. Sus credenciales dejan de funcionar en unos segundos, sin reiniciar la API.")
            return 0
        if args.generate:
            password = generatePassword()
        else:
            password = getpass.getpass("Contraseña nueva: ")
            if getpass.getpass("Repita la contraseña: ") != password:
                raise PublisherError("Las contraseñas no coinciden.")
        isNew = store.setUser(args.user, password)
    except ValueError as error:
        raise PublisherError(str(error)) from None
    print(f"Usuario '{args.user}' {'creado' if isNew else 'actualizado (contraseña rotada)'}. "
          "La API lo aplica en unos segundos, sin reiniciar.")
    if args.generate:
        print("Contraseña generada (cópiela ahora en la conexión de Power Automate; no se vuelve a mostrar):")
        print(password)
    return 0


def runHashPassword(user: str) -> int:
    import getpass

    from .api.security import hashPassword

    if ":" in user or ";" in user or not user.strip():
        raise PublisherError("El usuario no puede estar vacío ni contener ':' o ';'.")
    password = getpass.getpass("Contraseña: ")
    if len(password) < 16:
        raise PublisherError("Use una contraseña de al menos 16 caracteres.")
    if getpass.getpass("Repita la contraseña: ") != password:
        raise PublisherError("Las contraseñas no coinciden.")
    print("Agregue esta línea a la variable de entorno PBIX_PUBLISHER_BASIC_USERS (varios usuarios separados por ';'):")
    print(f"{user.strip()}:{hashPassword(password)}")
    return 0


def runPortalProbe(container: Container, args) -> int:
    from pathlib import Path

    from .domain.errors import AuthenticationError
    from .infrastructure.auth.portal_clients import (
        defaultPortalCachePath, describePortalClient, resolvePortalClientId)
    from .infrastructure.auth.token_providers import DelegatedUserTokenProvider
    from .infrastructure.powerbi.portal_probe import probePortal, probeRequestTemplate

    settings = container.settings
    mainClientId = settings.clientId.lower()
    if args.client_id:
        try:
            clientId = resolvePortalClientId(args.client_id)
        except ValueError as error:
            raise PublisherError(str(error)) from None
    else:
        clientId = settings.portalAuth.clientId if settings.portalAuth else mainClientId
    if clientId == mainClientId:
        provider, clientName = container.delegatedProvider(), "Registro de aplicación principal (auth.clientId)"
    elif settings.portalAuth and clientId == settings.portalAuth.clientId:
        provider, clientName = container.portalProvider(), describePortalClient(clientId)
    else:
        if not settings.delegatedUsername:
            raise PublisherError("Configure auth.delegatedUsername (cuenta de servicio).")
        provider = DelegatedUserTokenProvider(
            settings.tenantId, clientId, settings.delegatedUsername,
            defaultPortalCachePath(Path(args.config).parent, clientId),
            loginCommand=f"portal-probe --client-id {args.client_id}",
        )
        clientName = describePortalClient(clientId)

    print(f"Cliente: {clientName} ({clientId})")
    try:
        provider.getAccessToken()
    except AuthenticationError:
        print(f"Inicie sesión como {settings.delegatedUsername} con este cliente:")
        provider.loginWithDeviceCode()
    urlTemplate, headers = probeRequestTemplate(settings.portalRecipeDefinition)
    result = probePortal(provider, settings.defaultWorkspaceId, args.report_id, urlTemplate, headers)
    recipe = settings.portalRecipeDefinition or {}
    if recipe.get("portalVersion"):
        from .infrastructure.powerbi.portal_version import PortalVersionResolver

        try:
            result["portalVersion"] = PortalVersionResolver.fromRecipe(recipe).describe()
        except PublisherError as error:
            result["portalVersion"] = {"error": str(error)}
    printJson({"client": clientName, "clientId": clientId, **result})
    return 0 if result["accepted"] else EXIT_PORTAL_REJECTED


def printJson(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pbixpublisher", description="API para publicar .pbix de SharePoint en Power BI.")
    parser.add_argument("--config", default="config.json", help="Ruta del archivo de configuración.")
    parser.add_argument("--verbose", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="Inicia la API (usar como servicio de Windows).")
    loginParser = commands.add_parser("login", help="Inicia sesión de la cuenta de servicio (device code).")
    loginParser.add_argument("--portal", action="store_true",
                             help="Sesión del cliente configurado en portalRecipe.auth (token de la receta del portal).")
    probeParser = commands.add_parser(
        "portal-probe", help="Diagnóstico de solo lectura: verifica si el portal acepta el token de un cliente.")
    probeParser.add_argument("--report-id", required=True, help="ID de un informe del área de trabajo central.")
    probeParser.add_argument("--client-id", help="Alias (powerbi-powershell, azure-cli, azure-powershell) o GUID. "
                                                 "Por defecto, el de portalRecipe.auth o el registro principal.")
    checkParser = commands.add_parser("check-file", help="Verifica que un archivo de SharePoint sea localizable, sin publicar.")
    linkParser = commands.add_parser("public-link", help="Genera o reutiliza el enlace público de un archivo ya publicado.")
    for fileParser in (checkParser, linkParser):
        fileGroup = fileParser.add_mutually_exclusive_group(required=True)
        fileGroup.add_argument("--list-item-id", type=int)
        fileGroup.add_argument("--drive-item-id")
        fileGroup.add_argument("--file-path")
        fileParser.add_argument("--library")
        fileParser.add_argument("--site")
    jobsParser = commands.add_parser("jobs", help="Lista los trabajos recientes de la base local.")
    jobsParser.add_argument("--limit", type=int, default=20)
    commands.add_parser("check-config", help="Valida config.json y muestra un resumen (sin secretos).")
    userParser = commands.add_parser("user", help="Administra los usuarios de la autenticación Basic (sin reiniciar la API).")
    userCommands = userParser.add_subparsers(dest="userCommand", required=True)
    userSet = userCommands.add_parser("set", help="Crea un usuario o rota su contraseña.")
    userSet.add_argument("--user", required=True)
    userSet.add_argument("--generate", action="store_true",
                         help="Genera una contraseña aleatoria de 32 caracteres y la muestra una sola vez.")
    userRemove = userCommands.add_parser("remove", help="Elimina un usuario (revocación inmediata).")
    userRemove.add_argument("--user", required=True)
    userCommands.add_parser("list", help="Lista los usuarios y sus fechas (nunca muestra contraseñas ni hashes).")
    hashParser = commands.add_parser(
        "hash-password", help="Genera el hash de una contraseña para la autenticación Basic (no requiere config.json).")
    hashParser.add_argument("--user", required=True, help="Nombre de usuario que usará el conector.")
    inspectParser = commands.add_parser("inspect-link", help="Decodifica un enlace público existente.")
    inspectParser.add_argument("url")
    args = parser.parse_args(argv)

    from .infrastructure.runtime.log_files import attachLogFile, configureConsoleLogging

    configureConsoleLogging(logging.DEBUG if args.verbose else logging.INFO)

    try:
        if args.command == "hash-password":
            return runHashPassword(args.user)

        if args.command == "inspect-link":
            from .infrastructure.powerbi.embed_link_codec import decodePublicUrl

            printJson(decodePublicUrl(args.url))
            return 0

        try:
            settings = loadSettings(args.config)
        except FileNotFoundError:
            raise PublisherError(f"No existe el archivo de configuración '{args.config}'. Copie config.example.json.") from None
        except (ValueError, KeyError) as error:
            raise PublisherError(f"Configuración inválida en '{args.config}': {error}") from None
        logging.getLogger().setLevel(logging.DEBUG if args.verbose else settings.logging.level)
        container = Container(settings)

        if args.command == "check-config":
            return runCheckConfig(container, args.config)

        if args.command == "login":
            if args.portal and settings.portalAuth is None:
                raise PublisherError("Configure portalRecipe.auth.clientId antes de 'login --portal' (ver README).")
            (container.portalProvider() if args.portal else container.delegatedProvider()).loginWithDeviceCode()
            print("Sesión guardada correctamente.")
            return 0

        if args.command == "portal-probe":
            return runPortalProbe(container, args)

        if args.command == "user":
            return runUserCommand(container, args)

        if args.command == "check-file":
            reference = FileReference(args.site, args.library, args.list_item_id, args.drive_item_id, args.file_path)
            source = container.fileRepository().resolve(reference)
            policy = container.policy()
            try:
                policy.ensureFileAllowed(source.fileName, source.sizeBytes)
                policy.ensureAreaFolder(source.areaFolder, source.fileName)
                validation = "OK: el archivo puede publicarse."
            except PublisherError as error:
                validation = f"No publicable: {error}"
            printJson({**source.__dict__, "sizeMb": round(source.sizeMb, 2), "validation": validation})
            return 0

        if args.command == "jobs":
            from .api.schemas import toJobModel

            for job in container.jobStore().listRecent(limit=args.limit):
                printJson(toJobModel(job).model_dump(mode="json", exclude={"links"}))
            return 0

        if args.command == "public-link":
            from .api.schemas import toPublicLinkModel

            reference = FileReference(args.site, args.library, args.list_item_id, args.drive_item_id, args.file_path)
            printJson(toPublicLinkModel(container.publicLinkUseCase().execute(reference)).model_dump(mode="json"))
            return 0

        if args.command == "serve":
            import uvicorn

            from .infrastructure.runtime.single_instance_lock import SingleInstanceLock

            api = container.settings.api
            logFile = attachLogFile(container.settings.logging)
            if logFile:
                logging.getLogger("pbixpublisher").info("PbixWebPublisher %s. Log en %s.", __version__, logFile)
            lock = SingleInstanceLock(container.settings.jobs.lockFile)
            if not lock.acquire():
                logging.getLogger("pbixpublisher").error(
                    "Ya hay una instancia de la API en este equipo (%s).", container.settings.jobs.lockFile)
                return EXIT_ALREADY_RUNNING
            with lock:
                uvicorn.run(
                    container.app(), host=api.host, port=api.port, log_level="info",
                    proxy_headers=False,   # la IP de origen es la de la conexión real (no hay proxy delante)
                    log_config=None,       # uvicorn usa el log de la API (consola y archivo, con secretos ocultos)
                    ssl_certfile=str(api.sslCertFile) if api.sslCertFile else None,
                    ssl_keyfile=str(api.sslKeyFile) if api.sslKeyFile else None,
                )
            return 0
    except PublisherError as error:
        logging.getLogger("pbixpublisher").error("%s", error)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
