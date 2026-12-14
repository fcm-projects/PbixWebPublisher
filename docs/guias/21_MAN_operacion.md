<p align="center"><img src="img/cover-ops.png" alt="Manual de operación de PbixWebPublisher" width="100%"></p>

# Guía de operación

**PbixWebPublisher 1.0** · Para TI que opera el servicio, incluido personal nuevo

Cómo comprobar, mantener y recuperar PbixWebPublisher en el servidor, paso a paso y sin improvisar. La instalación está en la [guía de despliegue](20_MAN_despliegue.md).

En los ejemplos, `C:\Despliegue\PbixWebPublisher` es la carpeta de instalación, `<servidor>` el nombre completo del servidor (con su dominio) y `svc-pbixpublisher` la cuenta local que ejecuta la API. Cámbialos por los de tu instalación.

## Cómo usar esta guía

Cada tarea es una **receta** con una ficha (cuándo usarla, riesgo, tiempo y efecto en el servicio), pasos con el comando completo para copiar y pegar, y lo que debe aparecer en pantalla. Los recuadros de color significan:

> [!TIP]
> **Debe aparecer:** lo que muestra la pantalla si todo salió bien. Compáralo antes de seguir.

> [!CAUTION]
> **No hagas esto:** errores que pueden dejar el servicio sin funcionar o exponer información.

> [!NOTE]
> **Si sale algo distinto:** qué revisar. Si no se resuelve, detente y avisa al responsable del servicio.

> [!IMPORTANT]
> **Reglas de oro**
> 1. **Siempre PowerShell como administrador.** El título de la ventana debe decir «Administrador». La ventana negra de Símbolo del sistema (cmd) no entiende estos comandos.
> 2. **Prepara la ventana cada vez que abras una nueva** (receta 0).
> 3. **Copia el bloque completo y compara el resultado.** Si ves algo distinto, detente: no repitas comandos al azar ni pruebes variantes.
> 4. **Antes de cambiar `config.json`, respáldalo y valídalo** (receta 3).
> 5. **Nunca borres `.secrets`, `.cache`, `data` ni `logs`**, y nunca envíes contraseñas por correo o chat.
> 6. **Anota cada intervención:** fecha, qué hiciste y por qué.

### Índice de recetas

| N.° | Receta | Riesgo |
|---|---|---|
| 0 | [Preparar la ventana de PowerShell](#receta-0-preparar-la-ventana-de-powershell) | Bajo |
| 1 | [Ver el estado en el servidor](#receta-1-ver-el-estado-en-el-servidor) | Bajo |
| 2 | [Ver el estado desde otro equipo](#receta-2-ver-el-estado-desde-otro-equipo) | Bajo |
| 3 | [Cambiar `config.json` y aplicar el cambio](#receta-3-cambiar-configjson-y-aplicar-el-cambio) | Alto |
| 4 | [Detener por mantenimiento y reanudar](#receta-4-detener-por-mantenimiento-y-reanudar) | Medio |
| 5 | [Leer el log y buscar errores](#receta-5-leer-el-log-y-buscar-errores) | Bajo |
| 6 | [Renovar una sesión vencida](#receta-6-renovar-una-sesión-vencida) | Bajo |
| 7 | [Rotar la contraseña del conector sin cortar el servicio](#receta-7-rotar-la-contraseña-del-conector-sin-cortar-el-servicio) | Medio |
| 8 | [Dar o quitar acceso a un equipo](#receta-8-dar-o-quitar-acceso-a-un-equipo) | Medio |
| 9 | [Cambió la contraseña de la cuenta de Windows](#receta-9-cambió-la-contraseña-de-la-cuenta-de-windows) | Medio |
| 10 | [Actualizar a una nueva versión](#receta-10-actualizar-a-una-nueva-versión) | Alto |
| 11 | [Reiniciar el servidor](#receta-11-reiniciar-el-servidor) | Medio |
| 12 | [Respaldar la configuración](#receta-12-respaldar-la-configuración) | Bajo |
| 13 | [Desinstalar las tareas](#receta-13-desinstalar-las-tareas) | Alto |
| 14 | [Carpeta compartida: publicar, revisar la Papelera y recuperar un archivo](#receta-14-carpeta-compartida-publicar-revisar-la-papelera-y-recuperar-un-archivo) | Bajo |

---

## Antes de cualquier tarea

### Receta 0. Preparar la ventana de PowerShell

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Cada vez que abras una ventana nueva de PowerShell para trabajar en el servidor. | Bajo | 1 min | Ninguno: solo prepara la ventana. |

**1.** Abre PowerShell como administrador: **Inicio** → escribe **powershell** → clic derecho en «Windows PowerShell» → **Ejecutar como administrador**.

> [!NOTE]
> El título debe empezar con «Administrador: Windows PowerShell» y la línea debe empezar con `PS`. Si empieza con `C:\Windows\System32>` sin `PS`, es Símbolo del sistema: escribe `powershell` y Enter.

**2.** Copia y pega este bloque completo. Activa los scripts solo en esta ventana, entra a la carpeta y crea el atajo `pbix`:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
Set-Location C:\Despliegue\PbixWebPublisher
$api = (Get-Location).Path
$env:PYTHONPATH = "$api\src"
function pbix { & "$api\.venv\Scripts\python.exe" -m pbixpublisher --config "$api\config.json" @args }
```

> [!TIP]
> Ningún mensaje: la línea vuelve a mostrar `PS C:\Despliegue\PbixWebPublisher>`. Es normal.

**3.** Comprueba que el atajo funciona (solo lee, no cambia nada):

```powershell
pbix check-config
```

> [!TIP]
> Un resumen en JSON que incluye `"valid": true`. No muestra contraseñas.

> [!NOTE]
> «pbix no se reconoce»: el paso 2 no se pegó completo. «La ejecución de scripts está deshabilitada»: falta su primera línea. `"valid": false`: no reinicies la API; revisa el último cambio de `config.json` (receta 3).

---

## Comprobar el estado

### Receta 1. Ver el estado en el servidor

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Al empezar el día, después de cualquier cambio o cuando alguien reporte un problema. | Bajo | 1 min | Ninguno. |

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Status
```

> [!TIP]
> Cinco bloques: la tarea en *Running*, el monitor en *Ready*, dos procesos `python.exe`, la salud con `status` ok y las sesiones `principal` y `portal` en ok, y las últimas líneas del log sin errores.

| Bloque | Normal | Revisar si |
|---|---|---|
| Tarea programada | *Running*; último resultado «En ejecución (0x41301)» o 0x800710E0 | *Ready* sin proceso, o un código distinto |
| Monitor | *Ready* | Deshabilitado o con errores |
| Proceso de la API | Dos `python.exe`: el lanzador de `.venv` y el Python instalado | Ninguno |
| Salud | `status` ok, versión 1.0.0, sesiones en ok | `degraded` o «La API no responde» |
| Últimas líneas del log | Arranque, filtro de IP activo, solicitudes con 200 o 202 | `ERROR` repetidos |

### Receta 2. Ver el estado desde otro equipo

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Para confirmar que la red llega al servidor, por ejemplo desde la VPN. | Bajo | 1 min | Ninguno. |

En tu computadora, en PowerShell (no hace falta administrador):

```powershell
Test-NetConnection <servidor> -Port 8443
Invoke-RestMethod http://<servidor>:8443/api/v1/health | ConvertTo-Json -Depth 5
```

> [!TIP]
> `TcpTestSucceeded : True` y el JSON de salud con `"status": "ok"`. También sirve abrir `http://<servidor>:8443/docs`: arriba debe decir «En línea».

> [!NOTE]
> `TcpTestSucceeded : False`: revisa la VPN y usa el nombre completo del servidor. 403 `IpNotAllowed`: tu IP no está autorizada (receta 8).

---

## Detener, reanudar y aplicar cambios

### Receta 3. Cambiar `config.json` y aplicar el cambio

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Para cambiar un valor de la configuración (por ejemplo, la lista de informes autorizados). | **Alto** | 10 min | La API se reinicia: unos 30 segundos sin atender. |

**1.** Respalda el archivo y ábrelo con el Bloc de notas. Cambia solo el valor necesario, conserva comillas y comas, guarda con Ctrl+S y cierra:

```powershell
Copy-Item .\config.json (".\config.json.respaldo_" + (Get-Date -Format "yyyyMMdd_HHmm"))
notepad .\config.json
```

**2.** Valida el archivo antes de reiniciar:

```powershell
pbix check-config
```

> [!TIP]
> `"valid": true`. Si dice `false` o muestra un error, no sigas: corrige el archivo o restaura el respaldo (paso 4).

**3.** Aplica el cambio y comprueba:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Restart
.\deploy\PbixWebPublisherTask.ps1 -Action Status
```

> [!TIP]
> Primero «La API está detenida y las tareas deshabilitadas…» (es la fase de detención), luego «La API responde (versión 1.0.0, estado ok)» y el estado normal.

**4.** Solo si algo salió mal, restaura el último respaldo y reinicia:

```powershell
$ultimo = Get-ChildItem .\config.json.respaldo_* | Sort-Object LastWriteTime | Select-Object -Last 1
Copy-Item $ultimo.FullName .\config.json -Force
pbix check-config
.\deploy\PbixWebPublisherTask.ps1 -Action Restart
```

> [!CAUTION]
> No edites `config.json` con `Set-Content` u `Out-File` de PowerShell 5.1: agregan una marca invisible (BOM) que la API no acepta. Y no reinicies sin validar: `Restart` no revisa el archivo antes de detener la API.

La lista de IP autorizadas (receta 8) y los usuarios del conector (receta 7) **no necesitan reinicio**: se aplican solos en segundos.

### Receta 4. Detener por mantenimiento y reanudar

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Antes de un mantenimiento del servidor o de copiar archivos de una actualización. | Medio | 2 min | Sin servicio hasta reanudar. |

**1.** Detén la API (también deshabilita las tareas para que no vuelva a iniciarse sola):

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Stop
```

> [!TIP]
> «La API está detenida y las tareas deshabilitadas (use -Action Start para reanudar).»

**2.** Al terminar, reanuda:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Start
```

> [!TIP]
> «La API responde (versión 1.0.0, estado ok).» Los trabajos que estaban en la cola se retoman solos.

> [!CAUTION]
> No dejes la API detenida al terminar: con las tareas deshabilitadas no se recupera sola, ni siquiera reiniciando el servidor.

---

## Revisar el registro

### Receta 5. Leer el log y buscar errores

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Cuando una publicación falla o el estado muestra algo raro. | Bajo | 5 min | Ninguno. |

```powershell
# Últimas 50 líneas del log de la API
Get-Content .\logs\api.log -Tail 50 -Encoding UTF8
# Solo errores y advertencias recientes
Select-String -Path .\logs\api.log -Pattern "ERROR","WARNING" -SimpleMatch -Encoding UTF8 | Select-Object -Last 20
# Lo que hizo el monitor (reinicios automáticos)
Get-Content .\logs\monitor.log -Tail 20 -Encoding UTF8
```

> [!TIP]
> Líneas con fecha y hora. Lo normal son líneas `INFO` con solicitudes respondidas con 200 o 202. Un `ERROR` aislado puede ser un archivo inválido; varios seguidos indican un problema.

> [!NOTE]
> Si ves «pÃºblico», faltó `-Encoding UTF8`: el archivo está bien. Para buscar un trabajo concreto, reemplaza `"ERROR","WARNING"` por su `jobId`.

---

## Sesiones y credenciales

### Receta 6. Renovar una sesión vencida

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Cuando el estado muestra `degraded` o una sesión distinta de ok. | Bajo | 5 min | Ninguno: la API toma la sesión nueva sola. |

Las sesiones de la cuenta de servicio se renuevan solas mientras la API se usa. Pueden vencer si un administrador las revoca, si la cuenta se deshabilita, por acceso condicional, tras más de 90 días sin uso o si cambia la contraseña de la cuenta.

**1.** En el estado (receta 1), cada sesión trae su comando en `loginCommand`. Ejecuta solo el que corresponda:

```powershell
# Sesión «principal» (SharePoint, Fabric y API de Power BI):
pbix login
# Sesión «portal» (publicación desde SharePoint y enlaces públicos):
pbix login --portal
```

**2.** El comando muestra un código. Abre `https://microsoft.com/devicelogin`, escribe el código e inicia sesión con la **cuenta de servicio** (`auth.delegatedUsername`). Usa una ventana InPrivate si el navegador entra solo con otra cuenta.

> [!TIP]
> «Sesión guardada correctamente.» Después, el estado muestra la sesión en ok. No hace falta reiniciar la API.

> [!CAUTION]
> No inicies sesión con tu cuenta personal ni copies archivos de `.cache` desde otro equipo: la API rechaza una cuenta distinta de la configurada y las sesiones copiadas no sirven.

### Contraseña y hash: cómo se relacionan

<p align="center"><img src="img/llave.png" alt="La contraseña es la llave; el hash, la cerradura" width="100%"></p>

La contraseña del conector existe en dos lugares que se complementan. Quien la custodia en TI guarda la **llave**: la contraseña tal cual, para escribirla en Postman o en la conexión de Power Automate. El servidor guarda la **cerradura**: en `.secrets\basic_users.json` solo está el hash (`pbkdf2_sha256$600000$<sal>$<resultado>`), una huella que permite reconocer la contraseña pero no recuperarla. En cada llamada, la API calcula el hash de la contraseña recibida y lo compara: si coincide deja pasar; si no, responde 401.

| Situación | Qué se hace |
|---|---|
| Se pierde la contraseña | La API sigue funcionando; se genera una nueva (receta 7) y se actualizan las conexiones. |
| Se borra `basic_users.json` | Todas las llamadas reciben 401; se vuelve a crear el usuario. |
| Se rota la contraseña | Cambia el hash en el servidor; se actualizan las conexiones y el registro de TI. |

> [!TIP]
> **Para recordar:** el registro de TI es para personas y el archivo es para la API. Si alguien pide «recuperar» la contraseña desde el servidor, la respuesta es generar una nueva.

### Receta 7. Rotar la contraseña del conector sin cortar el servicio

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Si la contraseña pudo exponerse, si se perdió o por política periódica. | Medio | 15 min | Ninguno si se sigue el orden. |

**1.** Mira qué usuarios existen (no muestra contraseñas):

```powershell
pbix user list
```

**2.** Crea un usuario nuevo con contraseña aleatoria:

```powershell
pbix user set --user conector-powerautomate-2 --generate
```

> [!TIP]
> «Usuario 'conector-powerautomate-2' creado.» y debajo «Contraseña generada (cópiela ahora…)». Se muestra una sola vez: cópiala en este momento.

**3.** En Power Automate, **Datos → Conexiones**: edita la conexión de PbixWebPublisher con el usuario y la contraseña nuevos y prueba un flujo (o la acción *Estado del servicio*).

**4.** Solo cuando la conexión nueva funcione, revoca el usuario anterior:

```powershell
pbix user remove --user conector-powerautomate
```

> [!TIP]
> «Usuario 'conector-powerautomate' eliminado. Sus credenciales dejan de funcionar en unos segundos, sin reiniciar la API.»

**5.** Actualiza el registro de credenciales de TI.

> [!CAUTION]
> No revoques el usuario anterior antes de probar la conexión nueva (los flujos quedan con error 401), ni pegues la contraseña en correos, chats o capturas sin recortar.

---

## Control de acceso

### Receta 8. Dar o quitar acceso a un equipo

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Cuando un equipo de TI necesita usar Postman o el portal, o deja de necesitarlo. | Medio | 10 min | Ninguno para los flujos: la puerta de enlace del propio servidor siempre tiene acceso. |

**1.** Mira la configuración actual:

```powershell
.\deploy\PbixWebPublisherAccess.ps1 -Mode Ver
```

**2.** Edita la lista `$EquiposAutorizados` al inicio del script (una IP o rango por línea, entre comillas), guarda y cierra:

```powershell
notepad .\deploy\PbixWebPublisherAccess.ps1
```

**3.** Aplica la lista y confirma:

```powershell
.\deploy\PbixWebPublisherAccess.ps1 -Mode Lista
.\deploy\PbixWebPublisherAccess.ps1 -Mode Ver
```

> [!TIP]
> «Acceso permitido desde: … (además del propio servidor).» y «La API aplica la lista en unos segundos, sin reiniciar.» En `Ver`, la regla del firewall aparece habilitada con las mismas direcciones.

| Modo | Qué hace | Cuándo |
|---|---|---|
| `-Mode Lista` | Solo los equipos de la lista | Lo habitual |
| `-Mode RedInterna` | Toda la red de `$RedInterna` | Solo con autorización: abre el acceso a todos |
| `-Mode SoloLocal` | Solo el propio servidor; deshabilita la regla del firewall | Para cerrar el acceso de inmediato |
| `-Mode Ver` | Muestra la configuración actual | Siempre que quieras revisar |

> [!CAUTION]
> No edites la lista de IP a mano en `config.json`, ni aceptes la ventana de Windows que ofrece «permitir Python en la red»: esa regla abre el puerto a cualquier equipo. Si apareció, el modo `Ver` la advierte para deshabilitarla.

---

## Mantenimiento del servidor

### Receta 9. Cambió la contraseña de la cuenta de Windows

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Solo si alguien cambió la contraseña de `svc-pbixpublisher`. | Medio | 5 min | La API se reinicia. |

Se abrirá una ventana para escribir la contraseña nueva:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Install -RunAsUser "$env:COMPUTERNAME\svc-pbixpublisher"
```

> [!TIP]
> «Tareas registradas: la API arranca con el equipo…» y «La API responde (versión 1.0.0, estado ok).»

> [!NOTE]
> Último resultado 0x8007052E en el estado: la contraseña escrita no es la vigente; repite. Si la tarea queda en *Listo* sin ejecutarse, la cuenta perdió el derecho «Iniciar sesión como proceso por lotes» (guía de despliegue, 5.4).

### Receta 10. Actualizar a una nueva versión

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Cuando hay un paquete de actualización con su hash. | **Alto** | 15 min | Unos 30 segundos sin servicio. |

**1.** Copia el zip a `C:\Temp` y verifica su hash (debe coincidir con el que te entregaron). Cambia el nombre por el real:

```powershell
$zip = "C:\Temp\PbixWebPublisher_actualizacion.zip"
(Get-FileHash $zip -Algorithm SHA256).Hash
```

**2.** Respalda el código actual:

```powershell
$bk = "C:\Despliegue\Respaldo_PbixWebPublisher_" + (Get-Date -Format "yyyyMMdd_HHmm")
New-Item -ItemType Directory $bk | Out-Null
foreach ($d in "src","deploy","connector","postman","tests","docs","README.md") {
    if (Test-Path "$api\$d") { Copy-Item "$api\$d" $bk -Recurse }
}
Get-ChildItem $bk
```

**3.** Descomprime y copia sobre la instalación. El paquete no trae `config.json`, `.secrets`, `.cache`, `data`, `logs` ni `.venv`, que se conservan:

```powershell
Expand-Archive -Path $zip -DestinationPath C:\Temp\pwp_actualizacion -Force
Copy-Item "C:\Temp\pwp_actualizacion\PbixWebPublisher\*" $api -Recurse -Force
```

**4.** Valida, reinicia y comprueba:

```powershell
pbix check-config
.\deploy\PbixWebPublisherTask.ps1 -Action Restart
.\deploy\PbixWebPublisherTask.ps1 -Action Status
```

> [!TIP]
> `"valid": true`, «La API responde (versión …, estado ok)» y el estado normal.

**5.** Solo si algo salió mal, vuelve a la versión anterior:

```powershell
# Si cerraste la ventana, define antes la carpeta del respaldo: $bk = "C:\Despliegue\Respaldo_PbixWebPublisher_AAAAMMDD_HHMM"
.\deploy\PbixWebPublisherTask.ps1 -Action Stop
Copy-Item "$bk\*" $api -Recurse -Force
.\deploy\PbixWebPublisherTask.ps1 -Action Start
```

> [!CAUTION]
> No copies el paquete sin verificar el hash, ni borres la carpeta de instalación para «empezar de cero»: se perderían la configuración, los usuarios y las sesiones.

### Receta 11. Reiniciar el servidor

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Mantenimiento de Windows o actualizaciones del sistema. | Medio | 10 min | Sin servicio durante el reinicio; la puerta de enlace también se detiene. |

**1.** Avisa a quienes usen el servidor (la puerta de enlace puede atender otras conexiones) y reinicia:

```powershell
Restart-Computer
```

**2.** Al volver, espera unos 3 minutos, prepara la ventana (receta 0) y comprueba:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Status
Get-Service PBIEgwService | Select-Object Status, StartType
```

> [!TIP]
> La tarea en *Running* con hora de inicio posterior al reinicio, salud ok y `PBIEgwService` en *Running* y *Automatic*. La API vuelve sola en un par de minutos, sin que nadie inicie sesión.

### Receta 12. Respaldar la configuración

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Después de cada cambio de `config.json` o de los usuarios del conector. | Bajo | 2 min | Ninguno. |

```powershell
$destino = "C:\Despliegue\Respaldo_Config_" + (Get-Date -Format "yyyyMMdd_HHmm")
New-Item -ItemType Directory $destino | Out-Null
Copy-Item .\config.json, .\.secrets\basic_users.json $destino
Get-ChildItem $destino
```

> [!TIP]
> Los dos archivos listados en la carpeta nueva. `.cache` no se respalda: las sesiones se regeneran con la receta 6.

> [!CAUTION]
> No copies el respaldo a carpetas compartidas ni al correo: `basic_users.json` contiene los hashes de los usuarios.

### Receta 13. Desinstalar las tareas

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Solo para retirar el servicio o reinstalarlo en otro servidor, con autorización. | **Alto** | 2 min | El servicio deja de existir hasta reinstalarlo. |

Detiene la API y elimina las dos tareas; no borra archivos:

```powershell
.\deploy\PbixWebPublisherTask.ps1 -Action Uninstall
```

> [!TIP]
> «Tareas 'PbixWebPublisher' y 'PbixWebPublisher-Monitor' eliminadas.»


### Receta 14. Carpeta compartida: publicar, revisar la Papelera y recuperar un archivo

| Cuándo usarla | Riesgo | Tiempo | Efecto en el servicio |
|---|---|---|---|
| Para actualizar un informe existente sin duplicarlo, revisar el espacio de la carpeta o recuperar un archivo ya publicado. | Bajo | 5 min | Ninguno: la publicación reemplaza solo el informe indicado. |

La carpeta compartida (`sharedFolder.path`) tiene una carpeta por área, como la biblioteca de SharePoint. Al publicarse con éxito, cada archivo pasa a la carpeta `Papelera` con la fecha y hora delante del nombre (`añomesdiahoraminutosegundo_`) y se borra solo a los 90 días (`sharedFolder.trashRetentionDays`).

**Paso 1.** Ver qué archivos esperan publicarse y cuánto ocupa la Papelera:

```powershell
$carpeta = "C:\Despliegue\PbixCarpetaCompartida"
Get-ChildItem $carpeta -Recurse -File | Where-Object FullName -notlike "$carpeta\Papelera\*" | Select-Object FullName, @{n="MB"; e={[math]::Round($_.Length/1MB,1)}}
"Papelera: {0:N0} MB" -f ((Get-ChildItem "$carpeta\Papelera" -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1MB)
```

> [!TIP]
> La lista de archivos fuera de la Papelera (vacía si no hay pendientes) y el total en MB de la Papelera.

**Paso 2.** Publicar un archivo de la carpeta. Cambia la ruta `"Comercial/Ventas.pbix"` por la del archivo, relativa a la carpeta compartida:

```powershell
$base = "http://$($env:COMPUTERNAME):8443/api/v1"
$cred = Get-Credential -UserName "conector-powerautomate" -Message "Contraseña del conector"
$pair = "{0}:{1}" -f $cred.UserName, $cred.GetNetworkCredential().Password
$headers = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pair)) }
$body = @{ filePath = "Comercial/Ventas.pbix"; changeSummary = "Actualización" } | ConvertTo-Json
$job = Invoke-RestMethod "$base/shared-folder-uploads" -Method Post -Headers $headers -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType "application/json; charset=utf-8"
do { Start-Sleep 15; $job = Invoke-RestMethod "$base/publications/$($job.jobId)" -Headers $headers } until ($job.isFinal)
$job | Select-Object status, @{n="informe"; e={$_.result.reportId}}, @{n="error"; e={$_.error.message}}
```

> [!TIP]
> `status` `Succeeded` y el ID del informe. Si el informe ya existía, es el mismo ID: se reemplazó y conserva su enlace público. El archivo pasa a la Papelera.

> [!NOTE]
> `PolicyViolation` con «más de un informe» indica duplicados creados desde SharePoint: elimínalos en Power BI, dejando el que tiene el enlace público, y repite. `SourceNotFound` indica que la ruta no coincide con un archivo de la carpeta.

**Paso 3.** Recuperar un archivo de la Papelera: cambia la ruta de la primera línea por la del archivo. Se copia de vuelta a su carpeta, sin el prefijo de fecha:

```powershell
$archivo = "C:\Despliegue\PbixCarpetaCompartida\Papelera\Comercial\20261214112108_Ventas.pbix"
$destino = (Split-Path $archivo).Replace("\Papelera", "")
$nombre = (Split-Path $archivo -Leaf) -replace "^\d{14}_(\d+_)?", ""
Copy-Item $archivo (Join-Path $destino $nombre)
Get-ChildItem $destino
```

> [!TIP]
> El archivo con su nombre original en la carpeta del área. La copia de la Papelera se conserva hasta que venza.

La ruta (`sharedFolder.path`) y los días de la Papelera (`sharedFolder.trashRetentionDays`) se cambian con la [receta 3](#receta-3-cambiar-configjson-y-aplicar-el-cambio). Si la Papelera ocupa demasiado disco, reducir los días es la forma segura de liberar espacio.

---

## Monitoreo y problemas frecuentes

**Qué vigila el servicio por sí solo**

- **Monitor automático:** la tarea *PbixWebPublisher-Monitor* consulta la salud cada 5 minutos y reinicia la API si no responde en tres revisiones seguidas (registro en `logs\monitor.log`).
- **Estado de sesiones:** la salud pasa a `degraded` si una sesión vence, con el comando para renovarla.
- **Portal:** la parte superior de `/docs` muestra si la API está en línea y el estado de cada sesión.
- **Flujo diario recomendado:** un flujo programado (por ejemplo, a las 07:00) que use la acción *Estado del servicio* del conector y avise a TI por correo si el estado no es ok o si la API no responde.

| Síntoma | Qué hacer | Receta |
|---|---|---|
| La salud dice `degraded` | Renovar la sesión indicada en `loginCommand`. | 6 |
| «La API no responde» y la tarea en *Ready* sin proceso | Esperar 5 minutos (la revisión periódica la inicia) o `Start`; revisar el log. | 4 y 5 |
| Último resultado 0x8007052E | La contraseña de la cuenta de Windows cambió. | 9 |
| Último resultado 0x800710E0 | Normal: la revisión encontró la API en ejecución. | — |
| Un equipo recibe 403 `IpNotAllowed` | Agregar su IP o rango a la lista. | 8 |
| Los flujos reciben 401 | La contraseña de la conexión no coincide con un usuario vigente. | 7 |
| Las acciones del conector fallan sin llegar a la API | Revisar la puerta de enlace y el servicio `PBIEgwService`. | 11, paso 2 |
| Una publicación termina en `Failed` | Leer el código del error en el trabajo y en el log; la sección «Cuando algo falla» de `/docs` explica cada código. | 5 |
| Una publicación falla con `ImportFailed` o un 401 del portal | La publicación usa la sesión **portal**: renovarla. Si el mensaje dice «formato inesperado» y persiste, Microsoft pudo cambiar la API interna del portal: avisar a desarrollo con el mensaje completo. | 6 |
| Al volver a publicar desde SharePoint quedan dos informes con el mismo nombre | Es lo esperado en ese modo. Para actualizar un informe sin duplicarlo, usar la carpeta compartida. No borrar el anterior si tiene enlace público: el enlace apunta a él. | 14 |
| La subida desde la carpeta compartida falla con `PolicyViolation` «más de un informe» | Hay duplicados creados desde SharePoint: eliminarlos en Power BI, dejando el que tiene el enlace público, y repetir. | 14 |
| La carpeta compartida ocupa mucho disco | Revisar la Papelera y, si hace falta, reducir `sharedFolder.trashRetentionDays`. | 14 y 3 |
| La API no arranca después de un cambio | Validar `config.json`; si es inválido, restaurar el respaldo. | 3, paso 4 |
| El log muestra caracteres raros | Leerlo con `-Encoding UTF8`; el archivo está bien. | 5 |

## Lecciones aprendidas

Hallazgos de despliegues reales que conviene tener presentes:

| Hallazgo | Regla |
|---|---|
| Python instalado solo para un usuario queda en su perfil y la cuenta de servicio no lo ve | Instalar Python «for all users»; verificar con `Get-Content .venv\pyvenv.cfg`. |
| Versiones mínimas (`>=`) instalan paquetes más nuevos que los probados | `requirements.txt` con versiones exactas. |
| Los marcadores `<ID ...>` dan error en PowerShell | `<` es un operador reservado: reemplazarlos por el valor real, sin `< >`. |
| El navegador inicia sesión con otra cuenta automáticamente | Usar ventana InPrivate; la API rechaza una cuenta distinta de la configurada. |
| Ser propietario del registro de aplicación no da permisos en Power BI | Los permisos reales están en el área de trabajo y en SharePoint. |
| Una cuenta de administrador en la tarea no usa sus permisos de administrador | La tarea corre sin elevación: dar permiso explícito sobre la carpeta. |
| Una ventana nueva no conserva `$api` ni la función `pbix` | Repetir la receta 0 en cada ventana nueva. |
| `config.json` no admite comentarios | Las listas de acceso se editan en el script de acceso. |
| Subir un `.pbix` grande desde el servidor tardaba ~10 minutos y la API de Power BI cortaba los envíos largos | La publicación pide a Power BI que importe el archivo directamente desde SharePoint (1,8 GB en 2 min 22 s). |
| El clúster de Power BI responde en XML si la petición no indica el formato | Las llamadas al portal envían `Accept: application/json`, como el navegador. |
| Una copia de desarrollo y la instalada chocan en el mismo equipo | Ambas usan el puerto 8443: no ejecutar las dos a la vez. |
| La importación desde SharePoint siempre crea un informe nuevo | Para actualizar un informe sin duplicarlo, usar la carpeta compartida (subida con «crear o reemplazar»). |
| Subir por bloques de uno en uno desaprovecha la red | Bloques de 2 MB, 20 en paralelo, como el portal: 1840 MB en 4,6 min. |
| Exportar el HAR de una carga pesada desde DevTools falla o sale vacío | Usar `chrome://net-export` con *Strip private information* y sin *Include raw bytes*. |

---

Guías relacionadas: [Despliegue](20_MAN_despliegue.md) · [Referencia de la API](30_REF_api.md) · [Conector personalizado](32_MAN_conector-personalizado.md)
