<p align="center"><img src="img/cover-pm.png" alt="Guía de la colección de Postman" width="100%"></p>

# Guía de la colección de Postman

**PbixWebPublisher 1.0** · Para TI que prueba o da soporte

La colección `postman/PbixWebPublisher.postman_collection.json` trae las solicitudes ya armadas para probar la API sin escribir código. Cada solicitud tiene su explicación, guarda los datos que necesita la siguiente y verifica sola si la respuesta es la esperada.

> [!IMPORTANT]
> **Lo esencial en un minuto**
> - Importa la colección en un espacio de trabajo de tu cuenta y completa las variables en **Current value** (la contraseña, solo ahí).
> - Ejecuta en orden **0.1 → 1.1.1 → 1.1.2** (desde SharePoint) o **1.2.1 → 1.2.2** (desde la carpeta compartida); la espera se repite sola hasta que responde 200.
> - Revisa la pestaña **Test Results**: todo en verde significa que el paso cumplió lo esperado.

Sirve para comprobar que el servicio responde después de un cambio o un reinicio, reproducir un problema que reporta un flujo y aprender cómo funciona la API antes de integrarla.

> [!CAUTION]
> las solicitudes de publicación y de enlace público hacen cambios reales: crean o actualizan informes en Power BI y dejan un enlace visible en internet. Usa siempre un archivo de prueba.

---

## 1. Antes de empezar

| Necesitas | Detalle | Cómo comprobarlo |
|---|---|---|
| Postman | Aplicación de escritorio o web, con sesión iniciada. | Tu nombre aparece arriba a la derecha. |
| Acceso de red | Tu equipo debe estar en la lista de IP autorizadas de la API (con VPN, si trabajas fuera). | Abre `http://<servidor>:8443/docs` en el navegador: si carga, tienes acceso. |
| Credencial | Usuario del conector (o uno propio para pruebas) y su contraseña. | Pídela a TI; no viaja por correo ni por chat. |
| Archivo de prueba | Un `.pbix` dentro de una carpeta de área de la biblioteca o, para 1.2, copiado en la carpeta compartida del servidor. | Anota su ruta: `Área/Archivo.pbix`. |

Desde una VPN usa el nombre completo del servidor, con su dominio: el nombre corto suele no resolver.

## 2. Importar la colección

1. En Postman, elige el espacio de trabajo donde quieres guardarla (no uses *Scratch Pad*, que solo guarda en el equipo).
2. Pulsa **Import** y arrastra `PbixWebPublisher.postman_collection.json`.
3. Confirma con **Import**. Aparece la colección **PbixWebPublisher – API v1.0** con cinco carpetas (00 a 04). Las carpetas se organizan por tarea y, cuando una tarea se hace de dos formas, cada forma tiene su subcarpeta:

| Carpeta | Subcarpetas | Para qué |
|---|---|---|
| 00 · Servicio | — | Comprobar que la API responde. |
| 01 · Publicar | 1.1 Desde SharePoint · 1.2 Desde la carpeta compartida | Solicitar la publicación y esperar el resultado. |
| 02 · Consultar trabajos | — | Ver el último trabajo y los recientes (iguales para los dos modos). |
| 03 · Enlace público | 3.1 Por archivo de SharePoint · 3.2 Por ID de informe | Generar, reutilizar y consultar el enlace. |
| 04 · Validaciones | 4.1 Publicar · 4.2 Consultar | Rechazos esperados; no cambian nada. |
4. Abre la colección y revisa la pestaña **Overview**: ahí están el orden de ejecución y la lista de variables.

Si el asistente de IA de Postman propone cambiar las pruebas (por ejemplo, «Fix version assertion»), recházalo: las pruebas ya están ajustadas a la API. Si se modificaron por error, vuelve a importar el archivo.

## 3. Configurar las variables

Abre la colección → pestaña **Variables** → columna **Current value**. Guarda con Ctrl+S.

| Variable | Qué poner | Ejemplo | ¿Quién la llena? |
|---|---|---|---|
| `baseUrl` | Dirección de la API, sin barra al final | `http://<servidor>:8443` | Tú |
| `basicUser` | Usuario Basic | `conector-powerautomate` | Tú |
| `basicPassword` | Contraseña, **solo en Current value** | — | Tú |
| `filePath` | Ruta del archivo dentro de la biblioteca | `Finanzas/Informe de prueba.pbix` | Tú |
| `sharedFolderFilePath` | Ruta del archivo dentro de la carpeta compartida (subcarpeta 1.2) | `Finanzas/Informe de prueba.pbix` | Tú |
| `changeSummary` | Texto que queda en el historial | `Prueba de publicación` | Tú (opcional) |
| `jobId` | Número del trabajo creado | — | La solicitud 1.1.1 o 1.2.1 |
| `operationUrl` | Dirección para esperar el resultado | — | La solicitud 1.1.1 o 1.2.1 |
| `reportId` | ID del informe en Power BI | — | La solicitud 1.1.2, 1.2.2, 3.1.1 o 3.2.1 |
| `publicUrl` | Enlace público del informe | — | La solicitud 3.1.1 o 3.2.1 |
| `pollCount` | Contador interno de esperas | — | Las solicitudes 1.1.2 y 1.2.2 |

> [!CAUTION]
> **Seguridad:** *Initial value* se sincroniza con la nube de Postman y la ven quienes compartan la colección; *Current value* queda solo en tu equipo. Por eso la contraseña va únicamente en *Current value*.

## 4. Ejecutar las pruebas en orden

| Paso | Solicitud | Qué hace | Resultado esperado |
|---|---|---|---|
| 0.1 | Estado del servicio | Confirma que la API responde, su versión y el estado de las sesiones. | 200 con `status` ok |
| 1.1.1 | Importar desde SharePoint | Pide publicar el archivo de `filePath` (`POST /sharepoint-imports`). Guarda `jobId` y `operationUrl`. | 202 con estado `Queued` |
| 1.1.2 | Esperar el resultado | Consulta el avance hasta que termine. Guarda `reportId`. | 202 mientras avanza; 200 con `Succeeded` y, si ya existía un informe con ese nombre, la prueba *Duplicado creado* con el aviso |
| 1.2.1 | Subir desde la carpeta compartida | Pide subir el archivo de `sharedFolderFilePath` (`POST /shared-folder-uploads`); si el informe existe, lo reemplaza. | 202 con `file.source` `SharedFolder` |
| 1.2.2 | Esperar el resultado | Igual que 1.1.2. | 200 con `Succeeded`; si reemplazó, mismo `reportId` y la prueba *Aviso* «Se reemplazó el informe existente…» |
| 2.1 | Consultar el trabajo | Detalle completo del último trabajo, en cualquier estado. | 200 |
| 2.2 | Listar publicaciones | Trabajos recientes; admite filtro por estado. | 200 |
| 3.1.1 | Generar enlace público | Crea o reutiliza el enlace del archivo de `filePath` (`POST /public-links`). | 200 con `publicUrl` |
| 3.1.2 | Repetir solicitud | Comprueba que no se crea otro enlace. | 200 con el mismo `publicUrl` e `isNewLink` false |
| 3.2.1 | Enlace por ID de informe | Crea o reutiliza el enlace del informe de `reportId` (`POST /public-links/{reportId}`); es la forma para lo publicado desde la carpeta compartida. | 200 con `publicUrl` |
| 3.2.2 | Repetir solicitud por ID | Comprueba que no se crea otro enlace. | 200 con el mismo `publicUrl` e `isNewLink` false |
| 3.3 | Consultar enlace | Consulta el enlace registrado sin crear nada. | 200 con el mismo `publicUrl` |
| 4.1.1 a 4.2.2 | Validaciones | Casos que la API debe rechazar, en los dos modos. No cambian nada. | 400 o 404 con el código indicado |

- **0.1** no necesita contraseña. Si responde, la red, el filtro de IP y el servicio están en orden. Si una sesión aparece vencida, avisa a TI: la publicación no funcionará hasta renovarla.
- **1.1.1** y **1.2.1** responden al instante con el número de trabajo. Si el mismo archivo ya se estaba publicando, devuelve el mismo trabajo con `isDuplicate` true: no es un error.
- **1.1.2** y **1.2.2** responden 202 mientras Power BI importa o recibe el informe. El encabezado `Retry-After` indica cuántos segundos esperar (30, o 60 si el archivo supera 1 GB). Al final, 200 con `result` (ID, nombre y dirección del informe) o `error` si terminó en `Failed`.
- **1.2.1** requiere copiar antes el archivo en la carpeta compartida del servidor (`Área\Archivo.pbix`). Al publicarse, el archivo pasa a la Papelera de esa carpeta: para repetir la prueba, cópialo de nuevo.
- **3.1.1** y **3.2.1**, solo después de una publicación exitosa, y solo con informes autorizados: el enlace queda visible para cualquiera que tenga la dirección. Requiere que el informe esté en `policy.allowedReportNames`, que `policy.publicLinksEnabled` sea true y que la sesión del portal esté vigente. Abre el enlace en una ventana de incógnito para comprobarlo.

> [!TIP]
> **Cómo saber que todo salió bien:** en cada solicitud, la pestaña **Test Results** muestra todas las pruebas en verde (*Passed*). Una prueba en rojo indica qué falló en su propio título.

> [!NOTE]
> **Para explicarlo:** la colección es como una lista de verificación de un piloto antes de despegar: cada solicitud revisa una cosa y marca sola si está bien.

## 5. Ejecutar toda la colección de una vez

1. En los tres puntos de la colección, elige **Run collection**.
2. Deja marcadas las carpetas 00, 01 y 02. Dentro de 01, desmarca la subcarpeta 1.2 si no copiaste el archivo en la carpeta compartida. Marca 03 solo si el informe está autorizado para tener enlace público. La 04 se puede ejecutar siempre.
3. En **Delay** escribe 5000 (5 segundos entre solicitudes).
4. Pulsa **Run** y revisa el resumen: cada prueba aparece como *Passed* o *Failed*. Las esperas 1.1.2 y 1.2.2 se repiten solas hasta que el trabajo termina (máximo 120 veces).

## 6. Leer los resultados

En cada respuesta revisa: el **código de estado** (por ejemplo, 200 OK o 202 Accepted), la pestaña **Body** (los datos en JSON) y la pestaña **Test Results** (las comprobaciones automáticas; el título de cada prueba resume el resultado, incluso cuando falla).

## 7. Códigos de respuesta y qué hacer

| Código | Significa | Qué hacer |
|---|---|---|
| 200 | Correcto | Nada. |
| 202 | Aceptado; el trabajo sigue en curso | Esperar los segundos de `Retry-After` y volver a consultar (1.1.2 o 1.2.2). |
| 400 `InvalidRequest` | Solicitud incompleta o mal armada | Revisar `filePath` y el cuerpo. |
| 401 `Unauthorized` | Usuario o contraseña incorrectos o vacíos | Revisar `basicUser` y `basicPassword` (Current value). |
| 403 `IpNotAllowed` | Tu IP no está autorizada | Pedir a TI que la agregue. Con VPN, la IP puede cambiar. |
| 404 `SourceNotFound` | El archivo no existe en la biblioteca | Revisar la ruta: `Área/Archivo.pbix`, con mayúsculas y extensión. |
| 404 `JobNotFound` | El trabajo no existe o ya se depuró | Revisar el `jobId`. |
| 422 `PolicyViolation` | El archivo o el informe no cumple las reglas | Revisar el mensaje; pedir a TI que ajuste la política si corresponde. |
| 422 sin código | Falta un campo obligatorio (formato `detail`) | Revisar que el cuerpo tenga `file`. |
| 502 `ExternalService` | SharePoint, Power BI o Graph respondieron con error | Reintentar en unos minutos; si persiste, avisar a TI con el `jobId`. |
| 503 `ServiceNotAuthenticated` | La sesión de la cuenta de servicio venció | Avisar a TI para renovarla. |

El catálogo completo está en la [referencia](30_REF_api.md#3-códigos-de-error) y en la sección «Cuando algo falla» de `/docs`.

## 8. Problemas frecuentes

| Síntoma | Causa probable | Solución |
|---|---|---|
| *Could not send request*, ECONNREFUSED o tiempo agotado | Sin VPN, nombre corto del servidor o servicio detenido | Conectar la VPN, usar el nombre completo y abrir `/docs` en el navegador. |
| Todas las solicitudes dan 401 | La contraseña quedó en Initial value o vacía | Escribirla en Current value y guardar con Ctrl+S. |
| Ayer funcionaba y hoy da 403 `IpNotAllowed` | La VPN asignó otra IP | Pedir a TI que revise si la nueva IP está autorizada. |
| 1.1.2 o 1.2.2 siguen en 202 mucho tiempo | Archivo grande o importación lenta | Esperar; los archivos de más de 1 GB pueden tardar varios minutos. |
| La colección no aparece en otra computadora | Se importó en Scratch Pad o en otro espacio de trabajo | Importarla en un espacio de trabajo de tu cuenta. |
| Las pruebas fallan aunque la respuesta parece correcta | El asistente de IA de Postman cambió las pruebas | Volver a importar el archivo original. |

## 9. Después de probar

- Elimina los enlaces públicos de prueba en Power BI: engranaje → *Administrar códigos para insertar*. Quita también su fila en la lista de enlaces de SharePoint.
- No compartas capturas donde se vea la contraseña ni exportes la colección con la contraseña en Initial value.

---

Guías relacionadas: [Referencia de la API](30_REF_api.md) · [Conector personalizado](32_MAN_conector-personalizado.md)
