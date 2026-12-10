<p align="center"><img src="img/cover-ref.png" alt="Referencia de la API de PbixWebPublisher" width="100%"></p>

# Referencia de la API

**PbixWebPublisher 1.0** · Para TI que integra

Contrato de la API REST: operaciones, campos, respuestas, errores, configuración y comandos.

> [!NOTE]
> **En una frase:** se pide la publicación con la referencia del archivo, se recibe un número de trabajo al instante y se consulta hasta que termina; el enlace público se pide aparte. Con la API en marcha, la misma información se consulta en vivo en `/docs/referencia` (solo lectura) y se prueba en `/docs/consola`; el contrato OpenAPI 3.1 está en `/openapi.json`.

---

## 1. Modelo de organización

- **Un solo área de trabajo:** todos los informes se publican en el área central (`workspaceId`, obligatorio). La API rechaza cualquier otra.
- **Una carpeta por área:** cada área guarda sus `.pbix` en su carpeta de la biblioteca (`<Biblioteca>/<Área>/`, por ejemplo `Comercial` o `Finanzas`). La API publica el informe en una carpeta con el mismo nombre dentro del área de trabajo y la crea la primera vez.
- **Subcarpetas:** si hay subcarpetas dentro de la carpeta del área, el destino sigue siendo la carpeta de primer nivel.
- **Raíz de la biblioteca:** un archivo en la raíz se rechaza (`PolicyViolation`).
- **Nombres únicos:** si el nombre del informe ya existe en otra carpeta, la publicación se rechaza para no sobrescribir el informe de otra área. En la misma carpeta, el informe se reemplaza conservando su ID y su enlace público.

## 2. Operaciones

Base: `/api/v1`.

| Método y ruta | Operación del conector | Uso | Respuesta |
|---|---|---|---|
| `POST /publications` | `SubmitPublication` | Publicar en el área de trabajo (no crea enlaces) | **202** + `Location` + `Retry-After` |
| `GET /publications/{jobId}/operation` | `GetPublicationOperation` | Esperar el resultado (patrón asíncrono) | **202** mientras está en cola o en proceso; **200** al terminar |
| `GET /publications/{jobId}` | `GetPublication` | Consultar el estado | **200** siempre |
| `GET /publications?status=&limit=` | `ListPublications` | Listar publicaciones recientes | 200 |
| `POST /public-links` | `CreatePublicLink` | Generar o reutilizar el enlace público de un archivo ya publicado | **200** |
| `GET /public-links/{reportId}` | `GetPublicLink` | Consultar el enlace registrado de un informe | 200 / 404 |
| `GET /health` | `GetHealth` | Estado del servicio y de sus sesiones (sin autenticación) | 200 |

### 2.1 Solicitar una publicación

```json
POST /api/v1/publications
{
  "file": { "listItemId": 128 },
  "changeSummary": "Se agregó la medida de margen",
  "requestedBy": "ana@contoso.com"
}
```

| Campo | Obligatorio | Descripción |
|---|---|---|
| `file.listItemId` | Uno de los tres | ID del elemento de SharePoint (el que entregan los desencadenadores). Recomendado. |
| `file.driveItemId` | Uno de los tres | ID del archivo en Microsoft Graph. |
| `file.filePath` | Uno de los tres | Ruta dentro de la biblioteca, por ejemplo `Comercial/Ventas.pbix`. |
| `file.libraryName`, `file.siteUrl` | No | Solo si el archivo está en otra biblioteca o sitio que los configurados. |
| `changeSummary` | No | Texto que queda en el archivo y en el historial. |
| `requestedBy` | No | Correo de quien pide la publicación. |
| `callbackUrl` | No | URL HTTPS a la que se avisa al terminar (solo hosts de `api.allowedCallbackHosts`). |
| `workspaceId` | No | Si se envía, debe ser el área central. Lo recomendable es omitirlo. |

### 2.2 Respuesta de una publicación

```json
{
  "jobId": "5f0c...", "status": "Succeeded", "isFinal": true, "isDuplicate": false,
  "workspaceId": "a1b2...", "requestedBy": "ana@contoso.com",
  "file": { "name": "Ventas.pbix", "folder": "Comercial", "sizeMb": 312.4, "webUrl": "https://...", "itemId": "01AB..." },
  "result": { "reportId": "...", "reportName": "Ventas", "reportWebUrl": "https://app.powerbi.com/...",
              "publicUrl": null, "iframeHtml": null },
  "error": null,
  "links": { "self": ".../publications/5f0c...", "operation": ".../publications/5f0c.../operation" }
}
```

- **Estados:** `Queued` → `Running` → `Succeeded` | `Failed`. `isFinal` es verdadero en los dos últimos.

<p align="center"><img src="img/estados.png" alt="Estados de un trabajo" width="90%"></p>

- **Duplicados:** si se envía de nuevo la misma versión de un archivo mientras su trabajo está activo, la API devuelve ese mismo trabajo con `isDuplicate: true`.
- `result.publicUrl` solo informa el enlace vigente si el informe ya tenía uno (la republicación conserva el ID del informe y, por lo tanto, el enlace).
- **Espera:** `Retry-After` indica los segundos antes de volver a consultar (`tuning.retryAfterSeconds`, o `largeRetryAfterSeconds` para archivos de 1 GB o más).

### 2.3 Enlace público

```json
POST /api/v1/public-links
{ "file": { "listItemId": 128 } }
```

```json
{
  "reportId": "...", "reportName": "Ventas", "reportWebUrl": "https://app.powerbi.com/...",
  "publicUrl": "https://app.powerbi.com/view?r=...", "iframeHtml": "<iframe ...>",
  "isNewLink": true, "createdAt": "2026-12-07T16:43:15Z", "replacedUrl": null
}
```

Requisitos: el archivo debe haberse publicado antes (la columna *ID del informe* tiene valor), `policy.publicLinksEnabled` en `true`, el nombre del informe en `policy.allowedReportNames` y `portalRecipe.enabled` en `true`. Si el informe ya tiene enlace, se devuelve el mismo con `isNewLink: false`. La API escribe el enlace en la columna *Enlace público* del archivo y lo registra en la lista de enlaces.

**Enlaces eliminados o desactivados en Power BI:** antes de reutilizar un enlace registrado, la API confirma con una consulta de solo lectura (`portalRecipe.linkCheck`) que siga activo. Si alguien lo eliminó en *Administrar códigos para insertar*, genera uno nuevo, actualiza el registro y el archivo y responde `isNewLink: true` con el enlace anterior en `replacedUrl`. `GET /public-links/{reportId}` responde 404 `PublicLinkNotFound` mientras el enlace registrado no exista en Power BI. Si la verificación no puede hacerse, se conserva el enlace registrado y queda un aviso en el log.

### 2.4 Estado del servicio

```json
GET /api/v1/health
{
  "status": "ok", "version": "1.0.0", "pendingJobs": 0, "jobsByStatus": { "Succeeded": 2 },
  "sessions": [
    { "name": "principal", "description": "Publicación, SharePoint y Fabric (cuenta de servicio)",
      "status": "ok", "loginCommand": "login", "message": null },
    { "name": "portal", "description": "Enlaces públicos (receta del portal)",
      "status": "ok", "loginCommand": "login --portal", "message": null }
  ]
}
```

`status` es `degraded` si alguna sesión no está vigente; cada sesión trae el comando para renovarla. No expone cuentas ni tokens. El resultado se guarda `tuning.sessionCheckCacheSeconds` segundos.

## 3. Códigos de error

Todas las respuestas de error tienen la forma `{ "error": { "code": "...", "message": "..." } }`.

> [!TIP]
> En los flujos, decide por `error.code` (estable) y no por `message`, que puede cambiar de redacción.

| HTTP | Código | Causa |
|---|---|---|
| 400 | `InvalidRequest` / `Configuration` | Falta la referencia del archivo o es inconsistente; se envió `makePublic: true` (el enlace se pide con `POST /public-links`) |
| 401 / 403 | `Unauthorized` | Credencial inválida o ausente; falta el permiso `Publications.Submit` |
| 403 | `IpNotAllowed` | La IP de origen no está autorizada (`api.allowedClientIps`) |
| 404 | `SourceNotFound` / `JobNotFound` / `PublicLinkNotFound` | El archivo, el trabajo o el enlace no existe |
| 422 | `PolicyViolation` | No es `.pbix`, está vacío, supera `policy.maxSizeMb`, está en la raíz, el nombre existe en otra carpeta o se indicó otra área de trabajo; para enlaces: archivo sin publicar, fuera de la lista blanca o publicación web deshabilitada |
| 422 | *(sin código)* | Falta un campo obligatorio; FastAPI responde con el formato `detail` |
| 502 | `ExternalService` / `EmbedCode` | Error de SharePoint o Power BI; falló la receta del portal |
| 503 | `PublicLinksUnavailable` | El servicio de enlaces públicos no está configurado |
| 503 | `ServiceNotAuthenticated` | La cuenta de servicio no tiene sesión: ejecutar `login` o `login --portal` |

Un trabajo que termina en `Failed` trae el código y el mensaje en `error` (por ejemplo, `ImportFailed`).

## 4. Autenticación

| Modo (`api.authentication.mode`) | Uso |
|---|---|
| `basic` | Conector por la puerta de enlace y clientes de la red. Usuarios con hash PBKDF2-SHA256 de 600 000 iteraciones, administrados con `user set/remove/list`. |
| `entra` | Llamadas directas con token de Microsoft Entra ID (audiencia `api://pbixwebpublisher`, permiso `Publications.Submit`). |
| `apiKey` | Encabezado `X-Api-Key`; claves en la variable `PBIX_PUBLISHER_API_KEYS`, separadas por coma. |
| `none` | Solo con `api.host = 127.0.0.1`, para pruebas locales. |

`/health` y las páginas de `/docs` no piden credencial, pero sí pasan por el filtro de IP. La verificación Basic tarda lo mismo con un usuario inexistente que con una contraseña errónea.

## 5. Procesamiento en segundo plano

- **Carriles:** hasta `jobs.maxParallelUploads` archivos normales y `jobs.maxParallelLargeUploads` archivos de 1 GB o más a la vez (recomendado 3 y 1).
- **Bloqueo por modelo:** nunca se importan a la vez dos versiones del mismo informe.
- **Persistencia:** los trabajos se guardan en SQLite (`jobs.databasePath`); al reiniciar el servicio, los pendientes se reencolan. Los terminados se depuran tras `jobs.retentionDays`.
- **Instancia única:** `serve` no inicia si ya hay otra instancia en el equipo (código de salida 3).
- **Archivos grandes:** menos de 1 GB por envío multipart; 1 GB o más por ubicación temporal de carga y bloques (requiere área de trabajo PPU o Premium).
- **El archivo nunca pasa por el cliente:** la solicitud lleva solo la referencia y la API lo descarga de SharePoint. Así se evita el límite de tamaño de mensaje de Power Automate.

## 6. Seguridad

- Filtro de IP de origen con `api.allowedClientIps` (IP sueltas y rangos CIDR, IPv4 e IPv6; lista vacía = sin restricción). `127.0.0.1`, `::1` y las IP del propio servidor siempre se permiten y se detectan solas. La lista se relee sin reiniciar. La IP evaluada es la de la conexión real: no se confía en `X-Forwarded-For`.
- Los mensajes de error, el historial y el log ocultan credenciales temporales (firmas SAS de Azure Blob, `tempauth` de SharePoint), tokens y encabezados `Authorization`.
- Callbacks solo a hosts HTTPS de `api.allowedCallbackHosts`.
- Enlaces públicos solo por `POST /public-links`, con `policy.publicLinksEnabled` (desactivado por defecto) y lista blanca.
- La publicación no configura conexiones del modelo (puerta de enlace, credenciales de orígenes, actualización programada).
- HTTPS opcional con `api.sslCertFile` y `api.sslKeyFile` (PEM). Sin HTTPS, la contraseña Basic viaja sin cifrar: limita el acceso por IP.

## 7. Comandos

Se ejecutan con `python -m pbixpublisher --config config.json <comando>` (o la función `pbix` de la guía de despliegue).

| Comando | Uso |
|---|---|
| `serve` | Inicia la API (en producción la inicia la tarea programada) |
| `check-config` | Valida `config.json` y muestra un resumen sin secretos |
| `login` | Inicia sesión de la cuenta de servicio |
| `login --portal` | Inicia sesión con el cliente de `portalRecipe.auth` (token del portal) |
| `portal-probe --report-id ID [--client-id ALIAS]` | Diagnóstico de solo lectura: verifica si el portal acepta el token de un cliente |
| `check-file --list-item-id N` · `--file-path RUTA` | Verifica que un archivo se pueda localizar y sea publicable, sin publicar |
| `jobs --limit N` | Lista trabajos recientes desde la base local |
| `publish <ruta.pbix> --folder NOMBRE` | Prueba directa de la importación en una carpeta del área central |
| `public-link --list-item-id N` | Genera o reutiliza el enlace público de un archivo ya publicado |
| `user set --user NOMBRE [--generate]` · `user remove --user NOMBRE` · `user list` | Administra los usuarios Basic, sin reiniciar la API |
| `hash-password --user NOMBRE` | Genera el hash de una contraseña para la variable de entorno (alternativa al archivo) |
| `inspect-link <url>` | Decodifica un enlace público existente |

## 8. SharePoint

### 8.1 Carpetas por área

- Crea una carpeta de primer nivel por área (`Comercial`, `Finanzas`, etc.) y rompe la herencia de permisos: el grupo de autores del área con *Colaborar* en su carpeta; la cuenta de servicio con *Editar* en toda la biblioteca.
- El nombre de la carpeta es el nombre de la carpeta en Power BI: evita caracteres especiales y no lo cambies después (crearía una carpeta nueva).

### 8.2 Columnas de la biblioteca

Créalas con el nombre interno indicado (luego puede cambiarse el nombre visible). Si usas otros nombres, indícalos en `sharepoint.columns`.

| Nombre interno | Tipo | Uso |
|---|---|---|
| `ChangeSummary` | Varias líneas | Resumen del cambio (opcional) |
| `PublishStatus` | Elección: En proceso, Publicado, Error | Escrito por la API |
| `PublishMessage` | Varias líneas | Escrito por la API |
| `PublishedReportId` | Una línea | Escrito por la API |
| `PublicUrl` | Una línea | Escrito por la API |
| `PublishedAt` | Fecha y hora | Escrito por la API |
| `PublishJobId` | Una línea | Escrito por la API |

Los valores de estado y los mensajes se configuran en `sharepoint.texts`. Con `sharepoint.writeBack: false`, la API no escribe en el archivo.

### 8.3 Listas opcionales

- **Enlaces públicos** (`sharepoint.embedRegistryListName`): `Title`, `ReportId` (indexada), `WorkspaceId`, `PublicUrl`, `IframeHtml` (varias líneas, texto sin formato), `LinkCreatedAt`. Sin esta lista, el registro se guarda en `storage.registryPath`.
- **Historial** (`sharepoint.historyListName`): `Title`, `JobId`, `WorkspaceId`, `AreaFolder`, `ReportId`, `Outcome`, `Detail`, `PublicUrl`, `ChangeSummary`, `RequestedBy`, `ProcessedAt`.

## 9. Configuración

Todo lo que tiende a cambiar vive en `config.json`; `config.example.json` lo trae completo. La configuración se valida al arrancar: una clave desconocida, un valor vacío o un patrón mal formado detienen el inicio con un mensaje claro. Un cambio requiere reiniciar el servicio, salvo `api.allowedClientIps` y los usuarios Basic.

| Sección | Claves principales | Para qué |
|---|---|---|
| raíz | `workspaceId` | Área de trabajo central (única permitida) |
| `auth` | `tenantId`, `clientId`, `importAuthMode`, `delegatedUsername`, `tokenCachePath` | Registro de aplicación y cuenta de servicio |
| `api` | `host`, `port`, `publicBaseUrl`, `allowedClientIps`, `sslCertFile`, `sslKeyFile`, `enableDocs`, `allowedCallbackHosts` | Red, HTTPS, portal y callbacks |
| `api.authentication` | `mode`, `basicUsersFile`, `audiences`, `requiredPermission`, `allowedClientIds`, `apiKeyEnvVar` | Autenticación de entrada |
| `jobs` | `databasePath`, `workDir`, `maxParallelUploads`, `maxParallelLargeUploads`, `retentionDays` | Cola de trabajos |
| `logging` | `file`, `maxMb`, `backupCount`, `level` | Log con rotación (`"file": ""` deja solo la consola) |
| `tuning` | `httpTimeoutSeconds`, `httpMaxRetries`, `importPollSeconds`, `importTimeoutMinutes`, `largeFileThresholdMb`, `retryAfterSeconds`, `largeRetryAfterSeconds`, `sessionCheckCacheSeconds` | Tiempos y reintentos |
| `sharepoint` | `siteUrl`, `libraryName`, `columns`, `writeBack`, `embedRegistryListName`, `historyListName`, `texts` | Biblioteca, columnas, listas y textos |
| `policy` | `maxSizeMb`, `publicLinksEnabled`, `allowedReportNames` | Reglas de negocio |
| `portalRecipe` | `enabled`, `auth.clientId`, `portalVersion`, `portalVersionFallback`, `portalVersionSource`, `publicLink`, `linkCheck`, `steps`, `staticHeaders` | Receta de «Publicar en la web» |

| Qué puede cambiar | Dónde | Cuándo cambiarlo |
|---|---|---|
| Endpoints, encabezados y cuerpos del portal | `portalRecipe.steps`, `staticHeaders` | Si Microsoft cambia «Publicar en la web» (se recaptura con un HAR) |
| Cliente del token del portal | `portalRecipe.auth.clientId` | Si el portal deja de aceptar el cliente actual (validar con `portal-probe`) |
| Versión del portal | `portalRecipe.portalVersion` (`auto`), `portalVersionFallback`, `portalVersionSource` | Solo si la detección deja de funcionar (el log y `portal-probe` lo indican) |
| Formato del enlace público e iframe | `portalRecipe.publicLink`, `clusterNumber` | Si cambia el formato de `app.powerbi.com/view?r=` o el tamaño deseado del iframe |
| Tiempos, reintentos, umbral de archivo grande | `tuning` | Si cambian los límites de Power BI o la red |
| Estados y mensajes escritos en SharePoint | `sharepoint.texts` | Cambio de redacción (actualiza también los flujos que filtren por estado) |

**Se mantiene en código, a propósito:** las URL de las API oficiales (Power BI, Microsoft Graph, Fabric), documentadas y versionadas por Microsoft, cada una aislada en su módulo (`powerbi/`, `sharepoint/`, `fabric/`).

## 10. Token para la receta del portal

«Publicar en la web» no tiene una API oficial: la API usa la secuencia de llamadas del portal (`snapshots/embed`), aislada y configurable en `portalRecipe`. Esos endpoints responden **401** a los tokens del registro de aplicación propio; solo aceptan tokens de clientes públicos de Microsoft. Por eso, solo el paso del portal usa la sesión de un cliente oficial, configurado en `portalRecipe.auth.clientId`, con la misma cuenta de servicio:

| Alias | Cliente |
|---|---|
| `powerbi-powershell` | Módulo oficial de PowerShell para Power BI (MicrosoftPowerBIMgmt) |
| `azure-cli` | Microsoft Azure CLI |
| `azure-powershell` | Microsoft Azure PowerShell |

1. Ejecuta `portal-probe --report-id <ID> --client-id powerbi-powershell`: inicia sesión con la cuenta de servicio y consulta los códigos existentes del informe. **Solo lee; no crea nada.**
2. Si responde `"accepted": true`, pon ese alias en `portalRecipe.auth.clientId` y reinicia el servicio. Si responde `false`, prueba con `azure-cli` y luego con `azure-powershell`.
3. Si la sesión vence, la API responde `ServiceNotAuthenticated` indicando `login --portal`.

> [!WARNING]
> **Riesgos:** es un uso **no soportado** por Microsoft; el cliente o su aceptación pueden cambiar sin aviso. Si deja de funcionar, la publicación no se afecta: solo el enlace responde 502 `EmbedCode`. El token tiene los permisos de la cuenta de servicio en Power BI: protege `.cache` y limita la cuenta al área central. Las políticas de acceso condicional pueden bloquear el inicio de sesión por código de dispositivo de algunos clientes (el diagnóstico muestra el error `AADSTS…`). La versión del portal (`options.version`) se detecta sola desde la página pública del visor y se guarda 12 horas.

La API de carpetas de Fabric está en versión preliminar: valida la creación de carpetas y la importación en carpeta en tu área de trabajo antes de producción.

## 11. Documentación web

| Dirección | Contenido |
|---|---|
| `/docs` | Inicio: estado en vivo, primeros pasos, ciclo de una publicación, arquitectura interactiva, operaciones, errores, glosario, preguntas frecuentes y stack técnico |
| `/docs/referencia` | Referencia de solo lectura (ReDoc) generada desde `/openapi.json` |
| `/docs/consola` | Consola interactiva (Swagger UI): ejecuta llamadas reales; la contraseña no se guarda en el navegador |
| `/openapi.json` | Contrato OpenAPI 3.1 en español |
| `/docs/site.json` | Datos de la instalación para las páginas (nombre de la biblioteca) |

Se activa o desactiva con `api.enableDocs`. Todo se sirve desde el paquete, sin internet ni CDN, con una política de contenido que bloquea recursos externos.

## 12. Pruebas automáticas

```powershell
$env:PYTHONPATH = "src;tests"
python -m unittest discover -s tests -v
```

La suite no llama a servicios reales. `tests/test_end_to_end.py` levanta la API completa contra un simulador que responde con las formas observadas en Power BI, SharePoint y el portal: publicar, reutilizar y consultar enlaces, republicar conservando el ID, rechazos, fallos del portal, solicitudes simultáneas y enlaces eliminados en Power BI.

---

Guías relacionadas: [Despliegue](20_MAN_despliegue.md) · [Colección de Postman](31_MAN_coleccion-postman.md) · [Conector personalizado](32_MAN_conector-personalizado.md)
