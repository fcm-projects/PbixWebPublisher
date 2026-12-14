<p align="center"><img src="img/cover-con.png" alt="Guía del conector personalizado" width="100%"></p>

# Guía del conector personalizado

**PbixWebPublisher 1.0** · Para TI que crea flujos en Power Automate o Power Apps

El conector personalizado es la forma de llamar a la API desde Power Platform. Su definición está en `connector/apiDefinition.swagger.json` y su ícono en la misma carpeta.

> [!IMPORTANT]
> **Lo esencial en un minuto**
> - Créalo una vez por entorno importando `apiDefinition.swagger.json` (sección 3). El **host** debe ser el de `api.publicBaseUrl`.
> - Para usarlo, agrega una acción, busca **PbixWebPublisher** y crea la conexión con usuario, contraseña y la puerta de enlace del servidor (sección 5).
> - Hay dos acciones para publicar: **Importar un .pbix desde SharePoint** (envías el ID del archivo; crea el informe) y **Subir un .pbix de la carpeta compartida** (envías la ruta; reemplaza el informe si ya existe). Ambas devuelven el estado del trabajo (sección 6).

---

## 1. Qué es y cómo funciona

El conector es una «máscara» de la API: traduce las acciones de Power Automate en llamadas HTTP. No guarda datos ni tiene lógica propia; si cambia la API, basta con actualizar su definición.

La API está en la red interna, así que el conector llega a ella por la **puerta de enlace de datos local** instalada en el mismo servidor. El servicio de la puerta de enlace se conecta hacia Azure y recoge las solicitudes: no se abre ningún puerto de entrada desde internet.

| Pieza | Qué hace | Dónde está |
|---|---|---|
| Flujo de Power Automate | Pide la publicación y recibe el resultado | Nube de Microsoft |
| Conector personalizado | Convierte la acción en una llamada a la API | Power Platform |
| Puerta de enlace de datos local | Lleva la llamada de la nube a la red interna | Servidor de la API |
| API PbixWebPublisher | Valida, publica en Power BI y genera el enlace público | Servidor, puerto 8443 |

> [!NOTE]
> **Para explicarlo:** el conector es el control remoto del servicio y la puerta de enlace es un túnel seguro entre la nube de Microsoft y el servidor interno. El control remoto envía órdenes cortas; el trabajo pesado lo hace el servicio dentro de la red.

El archivo `.pbix` nunca pasa por la puerta de enlace: la solicitud lleva solo la referencia (unos cientos de bytes) y Power BI lo importa directamente de SharePoint.

**¿Por qué autenticación básica?** La puerta de enlace solo admite conectores sin autenticación, con Basic o con Windows; OAuth 2.0 queda para conectores en línea y la clave de API no se admite. Por eso la API usa `api.authentication.mode = "basic"`.

## 2. Requisitos

| Requisito | Detalle |
|---|---|
| Licencia | Power Automate Premium (los conectores personalizados son Premium). |
| Puerta de enlace | En línea, en modo estándar, en el servidor de la API; tu cuenta debe poder usarla. |
| Credencial | Un usuario Basic creado con `pbix user set --user conector-powerautomate --generate` (ver la [guía de operación](21_MAN_operacion.md#receta-7-rotar-la-contraseña-del-conector-sin-cortar-el-servicio)). |
| Archivo de definición | `connector/apiDefinition.swagger.json` (solo para crear o actualizar el conector). |
| Servicio en línea | `http://<servidor>:8443/docs` abre desde un equipo autorizado. |

## 3. Crear el conector (una vez por entorno)

### 3.1 Importar la definición

1. En **make.powerautomate.com**, entra a **Más → Conectores personalizados**.
2. **Nuevo conector personalizado → Importar un archivo OpenAPI**.
3. Nombre: **PbixWebPublisher**. Archivo: `apiDefinition.swagger.json`. **Continuar**.

### 3.2 Pestaña General

| Campo | Valor | Por qué |
|---|---|---|
| Ícono | `PbixWebPublisher_Icono.png` (carpeta `connector`) | Para reconocer el conector en los flujos. |
| Conectar mediante la puerta de enlace de datos local | Marcado | La API está en la red interna. |
| Esquema | HTTP (o HTTPS si configuraste certificado) | Según `api.publicBaseUrl`. |
| Host | El host y puerto de `api.publicBaseUrl` (por ejemplo, `<servidor>:8443`) | Power Automate sigue la dirección `Location` que devuelve la API para esperar el resultado; deben coincidir. |
| URL base | `/api/v1` | Prefijo de todas las operaciones. |

### 3.3 Pestaña Seguridad

Ya viene definida: **Autenticación básica**, con las etiquetas Usuario y Contraseña.

### 3.4 Pestaña Definición

Muestra las nueve acciones. No hace falta cambiar nada.

| Acción en Power Automate | Operación | Para qué |
|---|---|---|
| Importar un .pbix desde SharePoint | `SubmitSharePointImport` | Publica un archivo de la biblioteca: Power BI lo importa y crea el informe. |
| Subir un .pbix de la carpeta compartida | `SubmitSharedFolderUpload` | Publica un archivo de la carpeta compartida del servidor; reemplaza el informe si ya existe. |
| Consultar el estado de una publicación | `GetPublication` | Consulta un trabajo; responde al instante en cualquier estado. |
| Listar publicaciones recientes | `ListPublications` | Lista trabajos, con filtro por estado. |
| Generar enlace público | `CreatePublicLink` | Crea o reutiliza el enlace «Publicar en la web» de un archivo de SharePoint. |
| Generar enlace público por ID de informe | `CreateReportPublicLink` | Igual, por el ID del informe (lo publicado desde la carpeta compartida). |
| Consultar enlace público | `GetPublicLink` | Consulta el enlace registrado de un informe. |
| Estado del servicio | `GetHealth` | Estado de la API y sus sesiones (opciones avanzadas). |
| Operación asíncrona | `GetPublicationOperation` | Uso interno del conector; no aparece en los flujos. |

### 3.5 Guardar

Pulsa **Crear conector**. Después, el botón cambia a **Actualizar conector**.

## 4. Probar el conector

1. Pestaña **Prueba** → **Nueva conexión**.
2. Usuario y contraseña del conector, *Authentication Type: basic* y la puerta de enlace del servidor. **Crear conexión**.
3. Vuelve a **Prueba**, elige la conexión y prueba **GetHealth**.
4. Opcional: **SubmitSharePointImport** con la ruta de un archivo de prueba en `file.filePath` y luego **GetPublication** con el `jobId` devuelto.

> [!TIP]
> **Debe aparecer:** `GetHealth` responde 200 con `status` ok; `SubmitSharePointImport`, 202 con el trabajo en `Queued`; `GetPublication`, 200 con el estado.

La pestaña Prueba puede mostrar un aviso de validación sobre el campo `error` cuando vale `null`. Es informativo: la acción funciona igual.

## 5. Usar el conector en un flujo

1. En tu flujo, **Nuevo paso** → busca **PbixWebPublisher** (pestaña *Personalizado*).
2. La primera vez te pedirá crear la conexión: usuario, contraseña y la puerta de enlace. Las siguientes veces la reutiliza.
3. Elige la acción y completa sus campos (sección 6).

**Importante:** cada conexión guarda la contraseña. Si la contraseña cambia, edita las conexiones existentes (*Datos → Conexiones*) o crea una nueva.

## 6. Acciones principales

### 6.1 Importar un .pbix desde SharePoint

| Campo | Obligatorio | Qué poner |
|---|---|---|
| Archivo en SharePoint – ID del elemento | Sí (o la ruta) | El ID que entrega el desencadenador de SharePoint. Recomendado. |
| Ruta en la biblioteca (avanzado) | Si no hay ID | Carpeta de área y nombre, por ejemplo `Finanzas/Informe.pbix`. |
| Resumen del cambio | No | Texto que queda en el historial. |
| Solicitado por | No | Correo de quien pide la publicación. |
| ID del área de trabajo | No | No es necesario: siempre se publica en el área central. |

| Salida | Significado |
|---|---|
| ID del trabajo (`jobId`) | Número para consultar el avance. |
| Estado (`status`) | `Queued`, `Running`, `Succeeded` o `Failed`. |
| Terminado (`isFinal`) | Verdadero cuando el trabajo terminó, con éxito o con error. |
| `result`: ID, nombre y URL del informe | Datos del informe publicado. |
| `result`: Duplicado creado y Aviso (`duplicateCreated`, `notice`) | Verdadero si ya existía un informe con el mismo nombre y la importación creó otro junto a él; el aviso lo explica en español. |
| `error`: código y mensaje | Causa del fallo, cuando el estado es `Failed`. |

### 6.2 Subir un .pbix de la carpeta compartida

Para **actualizar un informe que ya existe** sin duplicarlo. El archivo debe estar copiado en la carpeta compartida del servidor, dentro de la carpeta de su área.

| Campo | Obligatorio | Qué poner |
|---|---|---|
| Ruta en la carpeta compartida | Sí | Carpeta de área, subcarpetas y nombre, por ejemplo `Finanzas/Informe.pbix`. |
| Resumen del cambio | No | Texto que queda en el historial. |
| Solicitado por | No | Correo de quien pide la publicación. |

Las salidas son las mismas que en 6.1. Si el informe ya existía, `result.reportId` es el mismo de antes: se reemplazó y conserva su enlace público. El archivo pasa a la Papelera de la carpeta.

### 6.3 Esperar el resultado: dos formas

| Forma | Cómo se configura | Cuándo usarla |
|---|---|---|
| **A. Patrón asíncrono** (la acción espera sola) | Deja la configuración de la acción como viene. | Pruebas y flujos simples. |
| **B. Bucle de consulta** (recomendada) | En la configuración de la acción, desactiva el **patrón asincrónico**. Agrega «Hasta que» `isFinal` sea verdadero con «Consultar el estado de una publicación» y un retraso de 30 segundos (máximo 120 vueltas). | Producción: controlas los tiempos y puedes avisar mientras tanto. |

### 6.4 Generar enlace público

Úsala solo después de una publicación exitosa y, según tu proceso, con la aprobación de TI. Recibe el mismo archivo (ID o ruta) y devuelve el enlace público, el código para insertar (`iframeHtml`), si es nuevo o reutilizado (`isNewLink`) y, si reemplazó uno eliminado, el anterior (`replacedUrl`). El informe debe estar autorizado en `policy.allowedReportNames`. Para lo publicado desde la carpeta compartida, usa **Generar enlace público por ID de informe** con el `result.reportId` del trabajo.

### 6.5 Estado del servicio

En las opciones avanzadas. Sirve para un flujo programado que avise a TI si una sesión de la cuenta de servicio vence (ver la [guía de operación](21_MAN_operacion.md#monitoreo-y-problemas-frecuentes)).

## 7. Ejemplo de flujo de publicación

Los flujos están fuera del alcance de la solución; este es un punto de partida:

1. Desencadenador **Para un archivo seleccionado** en la biblioteca de informes, con las entradas *Resumen del cambio* (texto) y *Solicitar enlace público* (sí/no).
2. **Importar un .pbix desde SharePoint** con el ID del elemento, el resumen y el correo de quien ejecuta (patrón asincrónico desactivado).
3. **Hasta que** `isFinal` sea verdadero: **Consultar el estado de una publicación** y un retraso de 30 segundos.
4. Si el estado es `Failed`: correo al solicitante y a TI con el código y el mensaje del error.
5. Si es `Succeeded`: correo con el enlace del informe (y, si *Duplicado creado* es verdadero, con el *Aviso*). Si se pidió enlace público: **Iniciar y esperar una aprobación** de TI y luego **Generar enlace público**.
6. Un ámbito con *Configurar ejecución posterior* (error o tiempo agotado) avisa a TI si la API no respondió.

Para **actualizar** un informe existente, el mismo flujo usa en el paso 2 **Subir un .pbix de la carpeta compartida** con la ruta del archivo copiado en la carpeta, y en el paso 5 **Generar enlace público por ID de informe** (normalmente el enlace ya existe y se reutiliza).

El desencadenador es manual a propósito: la API escribe el resultado en las columnas del archivo, y un desencadenador «cuando se crea o modifica un archivo» se volvería a disparar con esa escritura. Para automatizarlo, agrega una condición de desencadenador que excluya las modificaciones de la cuenta de servicio.

## 8. Actualizar o compartir el conector

**Actualizar cuando cambia la API:**

1. Abre el conector en *Conectores personalizados* y pulsa el ícono de edición.
2. Activa **Swagger editor** o vuelve a importar `apiDefinition.swagger.json` de la nueva versión.
3. Importar el archivo reemplaza el host por el que trae (`127.0.0.1:8443`): en la pestaña *General*, vuelve a poner el de `api.publicBaseUrl` y pulsa **Actualizar conector**.
4. Prueba `GetHealth`. Las conexiones existentes se mantienen.
5. Si una acción cambió de nombre, los flujos que la usan muestran error: reemplázala por la nueva y vuelve a conectar sus valores. En la actualización del 14/12/2026, *Publicar un .pbix de SharePoint* (`SubmitPublication`) pasó a **Importar un .pbix desde SharePoint** (`SubmitSharePointImport`), con los mismos campos.

**Compartir:** en la lista de conectores personalizados, **Compartir** permite que otra cuenta (por ejemplo, la que ejecutará los flujos) lo use. Cada usuario crea su propia conexión.

> [!CAUTION]
> Al compartir el conector, cada persona crea su propia conexión. No compartas la contraseña por correo o chat: entrégala por el canal que TI use para credenciales.

## 9. Errores frecuentes

| Síntoma | Causa probable | Solución |
|---|---|---|
| La acción falla sin llegar a la API (BadGateway o error de la puerta de enlace) | Puerta de enlace sin conexión o servicio detenido | Revisar en Power Platform → Puertas de enlace que esté en línea; en el servidor, el servicio `PBIEgwService`. |
| 401 `Unauthorized` | Usuario o contraseña de la conexión incorrectos | Editar la conexión con la credencial vigente. |
| 403 `IpNotAllowed` | La llamada llega desde una IP no autorizada | Con la puerta de enlace en el mismo servidor no debería ocurrir (la API permite sus propias IP). Avisar a TI. |
| 404 `SourceNotFound` | El archivo no existe en la biblioteca | Revisar el ID del elemento o la ruta. |
| 422 `PolicyViolation` | El archivo no cumple las reglas (tamaño, área, informes permitidos) | Revisar el mensaje del error. |
| 503 `ServiceNotAuthenticated` | Venció la sesión de la cuenta de servicio | Avisar a TI para renovarla. |
| La acción espera demasiado | Archivo grande o importación lenta | Usar la forma B (bucle de consulta). |
| La espera falla aunque la publicación termina | El host del conector no coincide con `api.publicBaseUrl` | Corregir el host (sección 3.2) o `publicBaseUrl`. |
| La acción *Publicar un .pbix de SharePoint* falla (404 o 405) tras actualizar la API | La operación cambió de nombre y de ruta (`sharepoint-imports`) | Actualizar el conector (sección 8) y reemplazar la acción por **Importar un .pbix desde SharePoint**. |
| 400 `Configuration` al subir desde la carpeta compartida | La carpeta compartida no está configurada en el servidor | Avisar a TI (`sharedFolder.path`). |
| `Failed` con `PolicyViolation` «más de un informe» al subir desde la carpeta | El informe tiene duplicados creados desde SharePoint | Eliminar los duplicados en Power BI, dejando el que tiene el enlace público, y repetir. |

---

Guías relacionadas: [Referencia de la API](30_REF_api.md) · [Colección de Postman](31_MAN_coleccion-postman.md) · [Operación](21_MAN_operacion.md)
