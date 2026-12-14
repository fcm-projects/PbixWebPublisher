<p align="center"><img src="img/cover-dep.png" alt="Guía de despliegue de PbixWebPublisher" width="100%"></p>

# Guía de despliegue

**PbixWebPublisher 1.0** · Para TI que instala

Cómo instalar, configurar, poner en segundo plano y verificar la API en Windows de forma repetible. La operación diaria está en la [guía de operación](21_MAN_operacion.md).

> [!IMPORTANT]
> **Lo esencial en un minuto**
> - Toda intervención se hace en **PowerShell como administrador**, preparando cada ventana nueva (paso 5.1).
> - Orden: entorno de Python → `config.json` → cuenta y permisos → usuario del conector → sesiones de Microsoft 365 → prueba en consola → tarea en segundo plano → acceso por red → conector.
> - La API corre con una cuenta local sin privilegios, arranca sola con el equipo y un monitor la reinicia si deja de responder.
> - Después de cada cambio se valida la configuración, se reinicia y se revisa el estado (sección 6).

En los ejemplos, `C:\Despliegue\PbixWebPublisher` es la carpeta de instalación, `<servidor>` el nombre completo del servidor (con su dominio) y `svc-pbixpublisher` la cuenta local que ejecuta la API. Ajústalos a tu instalación.

---

## 1. Qué se instala

- **La API** (Python, FastAPI) como la tarea **PbixWebPublisher** del Programador de tareas: sin consola ni sesión de usuario iniciada, con un minuto de espera al arrancar el equipo y una revisión cada cinco minutos que la inicia si se detuvo.
- **El monitor** (tarea **PbixWebPublisher-Monitor**): consulta `/health` cada cinco minutos; si la API no responde en tres revisiones seguidas, termina el proceso para que la revisión periódica lo vuelva a iniciar.
- **El log** en `logs\api.log` (10 MB, 10 copias), con tokens y firmas temporales ocultos.

La API no admite dos instancias a la vez. Si se reinicia a mitad de una publicación, al volver retoma los trabajos pendientes.

La API usa **dos identidades**: la cuenta de Windows ejecuta el proceso; la cuenta de Microsoft 365 (`auth.delegatedUsername`) publica en Power BI y lee SharePoint, y su sesión se guarda en `.cache`.

## 2. Requisitos previos

| Requisito | Detalle |
|---|---|
| Sistema operativo | Windows 10/11 o Windows Server 2016 o superior, de 64 bits. |
| Permisos | Administrador local para registrar las tareas, otorgar derechos y crear la regla del firewall. |
| Python | 3.13 o 3.14 de 64 bits, instalado con «Install for all users». |
| Conectividad saliente HTTPS (443) | `login.microsoftonline.com`, `api.powerbi.com`, `app.powerbi.com`, `*.analysis.windows.net`, `api.fabric.microsoft.com`, `graph.microsoft.com` y `<tenant>.sharepoint.com`. Durante la instalación, `pypi.org` y `files.pythonhosted.org`. |
| Puerto | 8443 libre (configurable en `api.port`). |
| Puerta de enlace | Puerta de enlace de datos local en modo estándar, en el mismo servidor, si se usará el conector de Power Automate. |

## 3. Preparar Microsoft 365

### 3.1 Registro de aplicación en Microsoft Entra ID

| Registro | Uso | Configuración |
|---|---|---|
| **PbixWebPublisher - Salida** | La API llama a Power BI, Fabric y Graph | Permisos delegados: Power BI Service `Dataset.ReadWrite.All`, `Report.ReadWrite.All`, `Workspace.ReadWrite.All` (también cubre las carpetas vía API de Fabric); Microsoft Graph `Sites.ReadWrite.All`. Consentimiento de administrador. «Permitir flujos de clientes públicos» habilitado. |
| **PbixWebPublisher - API** *(opcional)* | Solo para el modo de autenticación `entra` (llamadas directas con token, sin puerta de enlace) | *Exponer una API*: URI `api://pbixwebpublisher`, ámbito `Publications.Submit`. *Roles de aplicación*: `Publications.Submit`. |

El conector que pasa por la puerta de enlace usa autenticación básica, así que no necesita un registro propio.

### 3.2 Cuenta de servicio, área de trabajo y biblioteca

- Una cuenta de Microsoft 365 dedicada (no personal), con la licencia que exija el área de trabajo (PPU o Pro con capacidad Premium) y con «Publicar en la web» permitido por el administrador de Power BI.
- Esa cuenta como **Administrador** o **Miembro** del área de trabajo central (crear carpetas exige al menos Colaborador).
- Una biblioteca de SharePoint (por ejemplo, **Reportes PBIX**) con una carpeta de primer nivel por área y la cuenta de servicio con permiso de **Editar**. Las columnas y listas que usa la API están en la [referencia](30_REF_api.md#8-sharepoint).

## 4. Valores por entorno

El procedimiento es el mismo en una PC de pruebas y en el servidor; solo cambian estos valores:

| Clave de `config.json` | PC de pruebas | Servidor |
|---|---|---|
| `api.host` | `127.0.0.1` | `0.0.0.0` (toda la red, limitada por el filtro de IP) o `127.0.0.1` si solo la usará la puerta de enlace |
| `api.publicBaseUrl` | `http://127.0.0.1:8443` | `http://<servidor>:8443` (el mismo host que tendrá el conector) |
| `api.authentication.mode` | `none` o `basic` | `basic` (obligatorio) |
| `api.enableDocs` | `true` | `true` (protegido por el filtro de IP) o `false` |
| `auth.delegatedUsername` | Cuenta del analista | Cuenta de servicio de Microsoft 365 |
| Cuenta de Windows | Usuario actual | Cuenta local dedicada, sin privilegios y con contraseña sin caducidad |

## 5. Procedimiento

### 5.1 Preparar la ventana de PowerShell

*En cada ventana nueva.* Inicio → escribe **powershell** → clic derecho → **Ejecutar como administrador** (el título debe decir *Administrador*). Descomprime el paquete en la carpeta de instalación y ejecuta:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
Set-Location C:\Despliegue\PbixWebPublisher
$api = (Get-Location).Path
$env:PYTHONPATH = "$api\src"
function pbix { & "$api\.venv\Scripts\python.exe" -m pbixpublisher --config "$api\config.json" @args }
```

El permiso de scripts y la función `pbix` solo valen en esa ventana. Si abres otra, repite este paso.

### 5.2 Instalar el entorno de Python

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> [!TIP]
> **Debe aparecer:** cada paquete aparece como *Successfully installed*. `requirements.txt` fija versiones exactas, validadas con las pruebas automáticas.

**Sin acceso a pypi.org:** en otra PC, `pip download -r requirements.txt -d wheels`; en el servidor, `pip install --no-index --find-links wheels -r requirements.txt` (misma versión de Python).

### 5.3 Configurar `config.json`

Copia `config.example.json` como `config.json` y complétalo con el **Bloc de notas**:

```powershell
Copy-Item .\config.example.json .\config.json
notepad .\config.json
```

> [!CAUTION]
> No edites `config.json` con `Set-Content` de PowerShell 5.1: agrega una marca invisible (BOM) que la API no acepta.

Claves mínimas: `workspaceId`, `auth.tenantId`, `auth.clientId`, `auth.delegatedUsername`, `sharepoint.siteUrl`, `sharepoint.libraryName` y las de la sección 4. Para usar la carpeta compartida (actualizar informes sin duplicarlos), además `sharedFolder.path` (en el servidor, `C:\Despliegue\PbixCarpetaCompartida`); vacío, el modo queda desactivado. Todas las claves se describen en la [referencia](30_REF_api.md#9-configuración).

```powershell
pbix check-config
```

> [!TIP]
> **Debe aparecer:** resumen JSON con `"valid": true`, la dirección de escucha, el modo de autenticación, la ruta del log y si existen las sesiones. No muestra secretos.

### 5.4 Crear la cuenta de Windows y dar permisos

*Servidor.*

1. Crea la cuenta local `svc-pbixpublisher`, **sin privilegios de administrador** y con contraseña que no caduca. Guárdala donde TI custodia sus credenciales.
2. Otórgale el derecho **Iniciar sesión como proceso por lotes**: `secpol.msc` → Directivas locales → Asignación de derechos de usuario.
3. Da permisos sobre la carpeta y protege `.secrets` y `.cache` (solo Administradores, SYSTEM y la cuenta):

```powershell
$cuenta = "$env:COMPUTERNAME\svc-pbixpublisher"
icacls $api /grant "${cuenta}:(OI)(CI)M"
foreach ($folder in ".secrets", ".cache") {
  New-Item -ItemType Directory -Force $folder | Out-Null
  icacls $folder /inheritance:r /grant:r "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "${cuenta}:(OI)(CI)M"
}
```

4. Si se usará la carpeta compartida, créala y da a la cuenta permiso de modificación (el servicio lee los archivos y los mueve a la Papelera). Quién más puede escribir en ella, y si se comparte en la red, lo define TI:

```powershell
$carpeta = "C:\Despliegue\PbixCarpetaCompartida"
New-Item -ItemType Directory -Force $carpeta | Out-Null
icacls $carpeta /grant "${cuenta}:(OI)(CI)M"
```

Una cuenta de dominio cuya contraseña caduca por política dejaría la tarea sin arrancar. Sin el derecho de proceso por lotes, la tarea queda en *Listo* sin ejecutarse (error 2147943785).

### 5.5 Crear el usuario del conector

```powershell
pbix user set --user conector-powerautomate --generate
pbix user list
```

> [!TIP]
> **Debe aparecer:** *Usuario 'conector-powerautomate' creado* y una contraseña aleatoria de 32 caracteres que **se muestra una sola vez**. El archivo `.secrets\basic_users.json` guarda solo su hash. No requiere reiniciar la API. No envíes la contraseña por correo ni por chat.

### 5.6 Iniciar las sesiones de la cuenta de servicio

```powershell
pbix login
pbix login --portal
pbix portal-probe --report-id <ID de un informe del área central>
```

Cada `login` muestra un código y la dirección `https://microsoft.com/devicelogin`. Ingresa el código en un navegador e inicia sesión con la cuenta de `auth.delegatedUsername` (usa una ventana InPrivate si el navegador toma otra cuenta).

> [!TIP]
> **Debe aparecer:** *Sesión guardada correctamente* después de cada login y `"accepted": true` en `portal-probe`. Si responde `false`, repite con `--client-id azure-cli` y luego `azure-powershell` (ver la [referencia](30_REF_api.md#10-token-para-la-receta-del-portal)).

> [!CAUTION]
> Reemplaza `<ID de un informe del área central>` por el ID real, sin los signos `< >` (PowerShell los interpreta como operadores). No inicies sesión con una cuenta personal ni copies archivos `.cache` desde otro equipo: las sesiones se inician **en el servidor** y con la cuenta de servicio.

### 5.7 Probar la API en una consola

```powershell
pbix serve
# en otra ventana:
Invoke-RestMethod http://127.0.0.1:8443/api/v1/health | ConvertTo-Json -Depth 5
```

> [!TIP]
> **Debe aparecer:** `"status": "ok"`, la versión y cada sesión en `ok`. Detén la API con **Ctrl+C**: la tarea no se instala si la API sigue abierta en una consola.

### 5.8 Registrar la ejecución en segundo plano

```powershell
# PC de pruebas (usuario actual):
.\deploy\PbixWebPublisherTask.ps1 -Action Install
# Servidor (cuenta de servicio):
.\deploy\PbixWebPublisherTask.ps1 -Action Install -RunAsUser "$env:COMPUTERNAME\svc-pbixpublisher"
```

El script valida `config.json`, pide la contraseña de la cuenta (el Programador de tareas la guarda cifrada), registra las dos tareas, inicia la API y muestra su estado.

> [!TIP]
> **Debe aparecer:** *Tarea registrada…*, *La API responde (versión 1.0.0, estado ok)* y, en el estado, *Running* con el monitor *Ready*.

### 5.9 Abrir el acceso desde la red

*Solo si otros equipos llamarán a la API (Postman, scripts, portal).* `deploy\PbixWebPublisherAccess.ps1` aplica la misma lista en dos capas: `api.allowedClientIps` (la API la relee sola, sin reiniciar) y la regla «PbixWebPublisher API» del Firewall de Windows. Edita al inicio del script las listas `$EquiposAutorizados` y `$RedInterna`.

| Modo | Quién tiene acceso |
|---|---|
| `Lista` | Solo los equipos de la lista. |
| `RedInterna` | Toda la red interna. |
| `SoloLocal` | Solo el propio servidor (la puerta de enlace); deshabilita la regla del firewall. |
| `Ver` | Muestra la configuración actual sin cambiar nada. |

```powershell
.\deploy\PbixWebPublisherAccess.ps1 -Mode Lista
.\deploy\PbixWebPublisherAccess.ps1 -Mode Ver
```

> [!WARNING]
> Sin HTTPS, la contraseña viaja sin cifrar por la red: limita el acceso a equipos de confianza o configura `api.sslCertFile` y `api.sslKeyFile`. Desde una VPN, usa el nombre completo del servidor: el nombre corto suele no resolver.

### 5.10 Conectar el conector personalizado

Crea el conector con el host de `api.publicBaseUrl`, esquema HTTP (o HTTPS si lo configuraste), autenticación básica y la opción «Conectar mediante la puerta de enlace de datos local». El paso a paso está en la [guía del conector](32_MAN_conector-personalizado.md).

> [!TIP]
> **Debe aparecer:** `GetHealth` responde 200 desde la pestaña *Prueba* del conector.

### 5.11 Verificar el portal de documentación

Abre `http://<servidor>:8443/docs` desde un equipo autorizado. Debe mostrar «En línea» con la versión y las sesiones vigentes. La referencia (`/docs/referencia`) y la consola (`/docs/consola`) se generan desde el código instalado.

### 5.12 Verificar el funcionamiento desatendido

**1. Estado.** Muestra la tarea, el monitor, el proceso, la salud y las últimas líneas del log:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Status
```

> [!TIP]
> **Debe aparecer:** tarea en *Running*, monitor en *Ready*, dos procesos `python.exe` y salud `ok` con las sesiones en `ok`.

**2. Reinicio del equipo.** Reinicia, espera unos tres minutos, inicia sesión, prepara la ventana (5.1) y comprueba:

```powershell
Restart-Computer
# Después del reinicio, en una ventana preparada:
.\deploy\PbixWebPublisherTask.ps1 -Action Status
Get-Service PBIEgwService | Select-Object Status, StartType
```

> [!TIP]
> **Debe aparecer:** la hora de inicio del proceso es posterior al reinicio y la puerta de enlace está en *Running* y *Automatic*.

**3. Recuperación automática.** Finaliza los procesos `python.exe` de la API en el Administrador de tareas. En un máximo de cinco minutos debe haber un proceso nuevo (compruébalo con el paso 1).

**4. Prueba funcional.** Colección de Postman: 0.1, la subcarpeta 1.1 (o 1.2 para la carpeta compartida) y 2.1 (ver la [guía de Postman](31_MAN_coleccion-postman.md)).

**5. Log.** Sin `-Encoding UTF8`, PowerShell 5.1 muestra mal los acentos:

```powershell
Get-Content .\logs\api.log -Tail 20 -Encoding UTF8
```

## 6. Actualizar a una nueva versión

1. Copia el paquete de actualización a `C:\Temp` y comprueba su hash (debe coincidir con el que te entregaron). Cambia el nombre del archivo por el real:

```powershell
$zip = "C:\Temp\PbixWebPublisher_actualizacion.zip"
(Get-FileHash $zip -Algorithm SHA256).Hash
```

2. Respalda el código actual:

```powershell
$app = "C:\Despliegue\PbixWebPublisher"
$bk = "C:\Despliegue\Respaldo_PbixWebPublisher_" + (Get-Date -Format "yyyyMMdd_HHmm")
New-Item -ItemType Directory $bk | Out-Null
foreach ($d in "src","deploy","connector","postman","tests","docs","README.md") {
    if (Test-Path "$app\$d") { Copy-Item "$app\$d" $bk -Recurse }
}
```

3. Descomprime y copia sobre la instalación. El paquete no trae `config.json`, `.secrets`, `.cache`, `data`, `logs` ni `.venv`, que se conservan:

```powershell
Expand-Archive -Path $zip -DestinationPath C:\Temp\pwp_actualizacion -Force
Copy-Item "C:\Temp\pwp_actualizacion\PbixWebPublisher\*" $app -Recurse -Force
```

4. Solo si el paquete trae un `requirements.txt` distinto, reinstala las dependencias:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

5. Valida, reinicia y comprueba, en la ventana preparada (5.1):

```powershell
pbix check-config
.\deploy\PbixWebPublisherTask.ps1 -Action Restart
.\deploy\PbixWebPublisherTask.ps1 -Action Status
```

> [!TIP]
> **Debe aparecer:** `check-config` con `"valid": true`; `Restart` muestra primero *La API está detenida…* (fase de detención) y luego *La API responde*; `Status` con *Running*, *Ready* y salud `ok`.

**Revertir, solo si algo salió mal:**

```powershell
# Si cerraste la ventana, define antes la carpeta del respaldo: $bk = "C:\Despliegue\Respaldo_PbixWebPublisher_AAAAMMDD_HHMM"
.\deploy\PbixWebPublisherTask.ps1 -Action Stop
Copy-Item "$bk\*" $app -Recurse -Force
.\deploy\PbixWebPublisherTask.ps1 -Action Start
```

> [!CAUTION]
> No borres la carpeta de instalación para «empezar de cero»: se perderían la configuración, los usuarios y las sesiones.

## 7. Solución de problemas

| Síntoma | Causa | Acción |
|---|---|---|
| «La ejecución de scripts está deshabilitada» | El permiso temporal vale solo en la ventana donde se dio | Repetir el paso 5.1 en cada ventana nueva. |
| Los comandos fallan en la ventana negra | Es Símbolo del sistema (cmd), no PowerShell | Escribir `powershell` y Enter. |
| `config.json` deja de leerse tras editarlo | `Set-Content` de PowerShell 5.1 agrega BOM | Editarlo con el Bloc de notas. |
| La tarea queda en *Listo* sin ejecutarse (0x41303, error 2147943785) | La cuenta no tiene el derecho de proceso por lotes | Otorgarlo en `secpol.msc` (5.4). |
| Último resultado 0x8007052E | Contraseña incorrecta o cambiada de la cuenta de la tarea | Repetir `-Action Install` con la contraseña vigente. |
| `Status` muestra 0x800710E0 | La revisión periódica encontró la API ya en ejecución | Normal. |
| El proceso de la API aparece dos veces | `.venv\Scripts\python.exe` es un lanzador del Python instalado | Normal; `Stop` termina ambos. |
| Desde la VPN no conecta por el nombre corto | La VPN no agrega el sufijo del dominio | Usar el nombre completo del servidor. |
| `/health` con `"status": "degraded"` | Sesión de Microsoft 365 vencida | Ejecutar el comando que indica `/health` (`pbix login` o `pbix login --portal`). |
| El log muestra «pÃºblico» | PowerShell 5.1 lee el log como ANSI | `Get-Content` con `-Encoding UTF8`; el archivo está bien. |
| `shared-folder-uploads` responde 400 `Configuration` | La carpeta compartida no está configurada o no existe | Configurar `sharedFolder.path`, crear la carpeta y reiniciar; `check-config` muestra `"exists"`. |
| El archivo publicado no pasa a la Papelera | La cuenta del servicio no puede modificar la carpeta (el log dice «no se pudo liberar») | Darle permiso de modificación con `icacls` (5.4). |
| Windows ofreció permitir Python en la red | Esa regla abre el puerto a todos | Desactivarla (ver la [guía de operación](21_MAN_operacion.md#receta-8-dar-o-quitar-acceso-a-un-equipo)). |

---

Guías relacionadas: [Propuesta y alcance](10_PRO_propuesta-y-alcance.md) · [Operación](21_MAN_operacion.md) · [Referencia de la API](30_REF_api.md)
