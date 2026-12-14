<p align="center"><img src="img/cover.png" alt="PbixWebPublisher: publicar informes de Power BI sin pasos manuales" width="100%"></p>

# Propuesta de solución y alcance

**PbixWebPublisher 1.0** · Para jefaturas, analistas y TI

Qué resuelve PbixWebPublisher, cómo funciona, qué cubre y qué no. Está escrito para que cualquier persona lo entienda y pueda explicarlo: la **Parte 1** no usa términos técnicos y la **Parte 2** es para TI. Al final hay un guion para exponerlo en cinco minutos.

| Si eres… | Lee | Tiempo |
|---|---|---|
| Jefatura o responsable de un área | Lo esencial, Parte 1 y el guion del anexo | 15 min |
| Analista que prepara informes | Lo esencial y las secciones 3, 4, 5 y 11 | 10 min |
| Personal de TI | Todo, en especial la Parte 2 | 30 min |

> [!IMPORTANT]
> **Lo esencial en un minuto**
> 1. **El problema:** publicar un informe de Power BI depende de que una persona lo suba a mano, con permisos y destinos que cambian en cada caso.
> 2. **La solución:** PbixWebPublisher publica solo. El informe se toma de SharePoint y va a un único lugar central, ordenado por la carpeta de cada área.
> 3. **Sin esperas:** al pedir la publicación recibes un número al instante, como el ticket de un banco, y el servicio atiende por turnos.
> 4. **Con control:** el enlace para ver el informe en internet es un paso aparte, que se pide solo cuando hace falta y con aprobación de TI.
> 5. **Con registro:** queda anotado quién pidió, cuándo, con qué resultado y qué enlace se generó.

---

# Parte 1 · Para todos

## 1. Por qué lo necesitamos

*En una frase: publicar informes hoy depende de personas, permisos y tiempo.*

Cada área prepara sus informes en Power BI Desktop. Esos archivos (con extensión `.pbix`) tienen que publicarse en el servicio de Power BI para que otros los vean y, a veces, compartirse en internet con un enlace público. Hoy ese camino es manual y cada caso termina distinto.

<p align="center"><img src="img/antes-despues.png" alt="Publicación manual comparada con PbixWebPublisher" width="100%"></p>

> [!TIP]
> **Para recordar:** el problema no es Power BI, sino el camino manual para llegar a él: depende de quién tiene el archivo, los permisos y el tiempo.

## 2. La propuesta

*En una frase: guardas el informe en SharePoint, lo pides y PbixWebPublisher lo publica por ti.*

PbixWebPublisher es un servicio interno que trabaja de forma automática. No reemplaza a Power BI ni a SharePoint: los conecta y hace el trabajo repetitivo entre ambos, con cinco reglas simples.

| Regla | Qué significa | Ejemplo |
|---|---|---|
| **Un mismo orden, dos entradas** | Los informes se guardan en la carpeta de cada área: en la biblioteca de SharePoint o, para actualizar uno ya publicado, en la carpeta compartida del servidor. | Finanzas guarda en *Reportes PBIX › Finanzas* o en *carpeta compartida › Finanzas*. |
| **Un solo destino** | Todo se publica en el área de trabajo central de Power BI, con la misma carpeta del área. | El informe aparece en *Power BI › Finanzas*. |
| **Publicar y compartir son pasos distintos** | Publicar lo deja disponible para quienes tienen acceso en Power BI. El enlace público se pide aparte. | Un informe interno nunca sale a internet por accidente. |
| **Todo queda registrado** | Cada pedido es un «trabajo» con número, estado y resultado, también anotado en SharePoint. | Se sabe quién publicó qué y cuándo. |
| **Funciona solo** | Arranca con el servidor, se reinicia si falla y avisa si necesita atención. | Nadie tiene que encenderlo cada mañana. |

> [!NOTE]
> **Para explicarlo:** es como un mensajero interno. Tú dejas el paquete en tu casillero (la carpeta de SharePoint), pides el envío y el mensajero lo lleva siempre al mismo edificio (Power BI), al piso de tu área, y te deja constancia de la entrega.

## 3. Cómo funciona

*En una frase: solo el primer paso lo hace una persona; los demás ocurren solos.*

<p align="center"><img src="img/viaje.png" alt="El viaje de un informe en cuatro pasos" width="100%"></p>

**Un ejemplo de principio a fin.** Ana es analista de Finanzas y actualizó el informe de presupuesto:

1. **09:00** · Guarda «Presupuesto 2027.pbix» en la carpeta *Finanzas* de la biblioteca, como guarda cualquier archivo.
2. **09:01** · Pulsa el botón de publicar y escribe qué cambió: «Se agregó el margen por línea». Recibe un número de trabajo.
3. **09:01** · Su jefatura recibe la solicitud de aprobación (si el flujo del área la pide) y la aprueba.
4. **09:03** · PbixWebPublisher pide a Power BI que tome el archivo directamente de SharePoint y lo publique en la carpeta *Finanzas*. Incluso un informe de 1,8 GB queda publicado en unos 2 minutos y medio.
5. **09:04** · Ana recibe un aviso con el enlace al informe. En SharePoint, junto a su archivo, aparece «Publicado» con la fecha.

> [!NOTE]
> **¿Y si algo falla?** El trabajo termina en «Error» y el aviso dice el motivo con palabras simples; por ejemplo, que el archivo supera el tamaño permitido o que no está dentro de la carpeta de un área. Se corrige y se vuelve a pedir.

**Si el informe ya existe: actualizarlo sin duplicarlo.** Publicar desde SharePoint crea siempre un informe nuevo. Para actualizar uno que ya está publicado, conservando su dirección y su enlace público, se usa la carpeta compartida del servidor:

- **Ana copia** la nueva versión en *carpeta compartida › Finanzas* y pide la actualización.
- **El servicio espera** a que termine la copia, sube el archivo y reemplaza el informe: mismo informe, misma dirección, mismo enlace. Con 1,8 GB tarda unos 4,6 minutos.
- **El archivo pasa a la Papelera** de la carpeta, con la fecha y hora delante del nombre, y se puede recuperar durante 90 días.

## 4. Qué pasa mientras esperas

*En una frase: como en un banco, recibes un ticket y el servicio atiende por turnos.*

Publicar un informe puede tardar desde segundos hasta varios minutos. Por eso el servicio usa una **cola de trabajos**: recibe los pedidos, los ordena y los atiende por turnos, sin que nadie tenga que esperar en línea.

<p align="center"><img src="img/cola.png" alt="La cola de trabajos explicada con la fila de un banco" width="100%"></p>

<p align="center"><img src="img/estados.png" alt="Los cuatro estados de un trabajo" width="100%"></p>

- **Tiempo:** el número llega al instante; la publicación termina en segundos o minutos, según el tamaño. Power Automate consulta el avance solo, cada 30 segundos (60 si el archivo supera 1 GB).
- **Varios a la vez:** se atienden hasta tres informes en paralelo; los de más de 1 GB, de uno en uno.
- **Pedidos repetidos:** si se pide dos veces el mismo archivo mientras el primero sigue en proceso, se devuelve el mismo trabajo.
- **Si el servidor se reinicia:** al volver, el servicio retoma los trabajos que estaban en la fila.

## 5. El enlace público

*En una frase: compartir en internet es una decisión aparte, con aprobación de TI.*

<p align="center"><img src="img/enlace.png" alt="Cómo se pide y se controla un enlace público" width="100%"></p>

| | Informe publicado | Informe con enlace público |
|---|---|---|
| **¿Quién lo ve?** | Solo quienes tienen acceso al área de trabajo central. | Cualquier persona que tenga la dirección. |
| **¿Pide iniciar sesión?** | Sí, con la cuenta de la organización. | No. |
| **¿Quién lo autoriza?** | La jefatura del área (según el flujo). | TI, y solo para informes de la lista autorizada. |
| **¿Se puede retirar?** | Sí, quitando el informe o los permisos. | Sí: TI lo elimina en Power BI y deja de funcionar al instante. |

> [!CAUTION]
> Un enlace público es como una puerta sin llave. Úsalo solo con información que puede ser pública: nunca con datos personales, sueldos, costos o información de clientes.

## 6. Quién hace qué

*En una frase: las personas deciden y aprueban; PbixWebPublisher ejecuta y anota.*

<p align="center"><img src="img/roles.png" alt="Responsabilidades de cada participante" width="100%"></p>

R: realiza la tarea · A: la aprueba · I: recibe el aviso.

| Actividad | Analista | Jefatura | TI | Servicio |
|---|:-:|:-:|:-:|:-:|
| Preparar y guardar el informe en su carpeta | R | — | — | — |
| Pedir la publicación | R | I | — | — |
| Aprobar la publicación en el área de trabajo | I | A | — | — |
| Publicar en Power BI y registrar el resultado | I | — | — | R |
| Aprobar el enlace público | I | — | A | — |
| Generar o reutilizar el enlace | I | — | I | R |
| Operar el servicio y renovar sus accesos | — | — | R | I |

Las aprobaciones y los avisos los hacen los flujos de Power Automate de cada organización.

## 7. Beneficios

*En una frase: menos trabajo manual, más orden y control de lo que se comparte.*

<p align="center"><img src="img/beneficios.png" alt="Qué gana cada participante" width="100%"></p>

| Aspecto | Valor |
|---|---|
| **Tamaño por archivo** | Hasta 10 GB (`policy.maxSizeMb` = 10240); validado con un archivo de 1,8 GB: 2 min 22 s desde SharePoint y 4,6 min desde la carpeta compartida. |
| **Actualizar sin duplicar** | Desde la carpeta compartida: reemplaza el informe y conserva su dirección y su enlace público. |
| **Publicaciones a la vez** | Hasta 3 en paralelo, más los archivos de más de 1 GB, de uno en uno (configurable). |
| **Respuesta al pedir** | Inmediata: número de trabajo y dirección para consultar el avance. |
| **Funcionamiento** | Automático: arranca con el servidor y se recupera solo si deja de responder. |
| **Destinos permitidos** | Uno: el área de trabajo central, en la carpeta del área. |
| **Registro** | Cada publicación y cada enlace, con fecha, resultado y quién lo pidió. |

## 8. Alcance

*En una frase: la solución entrega el servicio y su conexión con Power Platform; los flujos que lo usan se construyen aparte.*

<p align="center"><img src="img/alcance.png" alt="Qué incluye la solución y qué se cubre aparte" width="100%"></p>

| No incluye | Por qué o cómo se cubre |
|---|---|
| Flujos de Power Automate y aplicaciones de Power Apps | Son las formas de usar el servicio, no parte de la integración. Se construyen con el conector. |
| Aprobaciones y correos de aviso | Los hacen esos flujos. |
| Credenciales de los orígenes de datos y actualización programada | Se configuran en Power BI por separado. |
| Publicar en otras áreas de trabajo | Decisión de diseño: un solo destino central. |
| Informes que no sean `.pbix` | Por ejemplo, informes paginados. |
| Mover o limpiar archivos en SharePoint | Lo hace otro proceso; el servicio solo publica y registra. |
| HTTPS con certificado | Opcional: se activa con configuración si hay un certificado. |
| Varios servidores a la vez | Un servidor con reinicio automático y reinstalación documentada. |

**Condiciones para que funcione**

- El área de trabajo central es PPU o Premium y sus lectores tienen la licencia que corresponde.
- La opción «Publicar en la web» está habilitada por el administrador de Power BI.
- La cuenta de servicio conserva sus permisos y su contraseña no se restablece sin coordinar con TI.
- Los nombres de las carpetas de área no cambian: un nombre nuevo crea otra carpeta en Power BI.

## 9. Seguridad

*En una frase: cuatro capas protegen el servicio, y el enlace público siempre pasa por TI.*

<p align="center"><img src="img/seguridad.png" alt="Las cuatro capas de seguridad" width="100%"></p>

> [!NOTE]
> **Para explicarlo:** es como un edificio. Hay que estar en la lista para entrar, tener la llave de la oficina y el conserje no tiene llave maestra. Además, el cuaderno de visitas anota quién vino, pero nunca la combinación de la caja fuerte.

## 10. Palabras que vas a escuchar

*En una frase: cada término técnico tiene un equivalente cotidiano.*

| Término | Qué es | Piénsalo como… |
|---|---|---|
| **`.pbix`** | El archivo de un informe de Power BI Desktop. | El documento original, antes de imprimirlo. |
| **Área de trabajo central** | El espacio de Power BI donde se publican todos los informes. | El edificio donde se exhiben, con un piso por área. |
| **Carpeta de área** | La carpeta de SharePoint de cada área, replicada en Power BI. | El casillero de cada área. |
| **Trabajo** | Cada pedido de publicación, con su número y estado. | El ticket del banco. |
| **Cola de trabajos** | El mecanismo que ordena los pedidos y los atiende por turnos. | La fila del banco. |
| **API** | La forma en que dos sistemas se piden cosas y se responden. | La ventanilla de atención. |
| **Flujo** | Una automatización de Power Automate. | Una receta que se ejecuta sola. |
| **Conector personalizado** | La pieza que permite usar el servicio desde un flujo. | El control remoto del servicio. |
| **Puerta de enlace** | El programa que conecta la nube de Microsoft con el servidor interno. | Un túnel seguro entre el edificio y la calle. |
| **Enlace público** | La dirección para ver un informe sin iniciar sesión. | Una puerta sin llave. |
| **Hash** | La huella de una contraseña: permite reconocerla, pero no recuperarla. | La cerradura, que reconoce la llave pero no la guarda. |
| **Sesión** | El permiso temporal con el que el servicio entra a Microsoft 365. | El pase de visitante, que se renueva cuando vence. |

## 11. Preguntas frecuentes

**Si subo una versión nueva del informe, ¿qué pasa?** Depende de dónde lo dejes. Desde SharePoint se publica como un informe nuevo, junto al anterior, y el aviso del resultado indica que ya existía uno con el mismo nombre. Desde la carpeta compartida se reemplaza el informe: conserva su dirección y su enlace público.

**¿Quién ve mi informe publicado?** Quienes tienen acceso al área de trabajo central. Nadie más, salvo que se genere un enlace público.

**¿Cuánto tarda?** Desde segundos hasta varios minutos, según el tamaño del archivo.

**¿Puedo publicar en el área de trabajo de mi equipo?** No: todo va al área central, dentro de la carpeta de tu área.

**¿Puedo guardar el archivo en cualquier carpeta?** Debe estar dentro de la carpeta de un área. Un archivo suelto en la raíz se rechaza.

**¿Qué pasa si dos áreas usan el mismo nombre de informe?** Se rechaza la segunda publicación, para no reemplazar el informe de otra área.

**¿Qué pasa con el archivo que dejo en la carpeta compartida?** Al publicarse, pasa a la Papelera de la carpeta con la fecha y hora delante del nombre; se puede recuperar durante 90 días. Si falla, se queda donde estaba.

**¿Qué hago si la publicación falla?** El aviso indica el motivo. Si no lo entiendes, escribe a TI con el número del trabajo.

## 12. Próximos pasos habituales

| Paso | Quién | Resultado |
|---|---|---|
| Flujo de publicación con aprobaciones y avisos | TI con las áreas | Los analistas piden publicaciones desde SharePoint. |
| Actualizar el conector y el flujo con los dos modos | TI | Publicar desde SharePoint y actualizar desde la carpeta compartida. |
| Flujo de monitoreo diario | TI | Aviso por correo si el servicio necesita atención. |
| Versión 2: reemplazo al importar desde SharePoint | Desarrollo y TI | Actualizar un informe desde SharePoint sin crear otro, conservando su ID y su enlace público. |
| Credenciales y actualización de los modelos | TI y dueños de los informes | Datos al día en los informes publicados. |
| HTTPS con certificado | TI y Redes | Comunicación cifrada entre equipos. |

---

# Parte 2 · Para TI

## 13. Arquitectura

*En una frase: una API interna entre SharePoint y Power BI, a la que Power Automate llega por la puerta de enlace.*

Los diagramas siguen las vistas más usadas en arquitectura de software: el modelo C4 (contexto y contenedores), UML (secuencia y estados) y la vista de despliegue.

### 13.1 Contexto (C4, nivel 1)

PbixWebPublisher no guarda informes: los toma de SharePoint o de la carpeta compartida y los deja en Power BI.

```mermaid
flowchart LR
  A["Analista del área<br/>Prepara el informe .pbix"]
  T["Equipo de TI<br/>Aprueba enlaces y opera el servicio"]
  R["Lector externo<br/>Ve el informe por el enlace público"]
  PA["Power Automate / Power Apps<br/>Flujos que piden la publicación"]
  S["PbixWebPublisher<br/>API que publica .pbix y genera enlaces"]
  SP["SharePoint<br/>Biblioteca de informes por área"]
  CF["Carpeta compartida<br/>En el servidor, para actualizar informes"]
  PBI["Power BI<br/>Área de trabajo central"]
  E["Microsoft Entra ID<br/>Identidad de la cuenta de servicio"]
  A -- "sube el .pbix" --> SP
  A -- "o lo copia para reemplazar" --> CF
  A -- "pide publicar" --> PA
  T -- "aprueba y supervisa" --> PA
  PA -- "solicita publicación y enlace" --> S
  PBI -- "toma el archivo" --> SP
  S -- "toma el archivo" --> CF
  S -- "importa, sube con reemplazo y crea el enlace" --> PBI
  S -- "obtiene tokens" --> E
  R -- "abre el enlace público" --> PBI
```

### 13.2 Contenedores (C4, nivel 2)

La API vive en la red interna; Power Automate llega a ella por la puerta de enlace, sin abrir puertos de entrada desde internet.

```mermaid
flowchart LR
  subgraph PP["Power Platform (nube de Microsoft)"]
    F["Flujo de Power Automate"]
    C["Conector personalizado<br/>OpenAPI 2.0, autenticación básica"]
  end
  subgraph SRV["Servidor Windows (red interna)"]
    G["Puerta de enlace de datos local<br/>modo estándar"]
    API["API PbixWebPublisher<br/>Python, FastAPI, uvicorn · puerto 8443"]
    Q[("Cola de trabajos<br/>SQLite")]
    K[("Configuración y sesiones<br/>config.json · .cache · .secrets")]
    D["Portal de documentación<br/>/docs"]
    CF[("Carpeta compartida<br/>y Papelera")]
  end
  subgraph M365["Microsoft 365 (nube)"]
    SP["SharePoint<br/>Microsoft Graph"]
    PBI["Power BI y Fabric<br/>API REST"]
    POR["Portal de Power BI<br/>Publicar en la web"]
    E["Microsoft Entra ID"]
  end
  F --> C --> G -- "HTTP local" --> API
  API --- Q
  API --- K
  API --- D
  API --- CF
  API -- "localiza el .pbix" --> SP
  API -- "importa desde SharePoint o sube con reemplazo" --> PBI
  API -- "crea o reutiliza el enlace" --> POR
  API -- "tokens (MSAL)" --> E
```

### 13.3 Secuencias de una publicación (UML)

La API responde al instante con un número de trabajo (202) y publica en segundo plano. El cliente consulta hasta que el trabajo termina. Desde SharePoint, Power BI toma el archivo de la biblioteca:

```mermaid
sequenceDiagram
  autonumber
  participant F as Flujo (Power Automate)
  participant G as Conector y puerta de enlace
  participant A as API PbixWebPublisher
  participant Q as Cola de trabajos
  participant S as SharePoint
  participant P as Power BI
  F->>G: Importar un .pbix desde SharePoint (ID del archivo)
  G->>A: POST /api/v1/sharepoint-imports
  A->>A: Filtro de IP, usuario y reglas del archivo
  A->>Q: Crear trabajo (Queued)
  A-->>F: 202 Accepted + jobId + Location
  Q->>A: Proceso en segundo plano toma el trabajo (Running)
  A->>S: Localizar el .pbix
  A->>P: Importar desde SharePoint en la carpeta del área
  P->>S: Tomar el archivo
  loop Hasta que termine
    F->>A: GET /publications/{jobId}
    A-->>F: 202 en curso o 200 terminado
  end
  A->>S: Registrar el resultado en el archivo
  A-->>F: 200 Succeeded (informe) o Failed (código de error)
```

Desde la carpeta compartida, el servicio espera a que termine la copia, sube el archivo (por bloques de 2 MB, 20 en paralelo, si pesa 1 GB o más), reemplaza el informe y mueve el archivo a la Papelera:

```mermaid
sequenceDiagram
  autonumber
  participant U as Analista o TI
  participant C as Carpeta compartida
  participant F as Flujo o cliente
  participant A as API PbixWebPublisher
  participant Q as Cola de trabajos
  participant P as Power BI
  U->>C: Copia el .pbix en la carpeta de su área
  F->>A: POST /api/v1/shared-folder-uploads (ruta del archivo)
  A->>A: Filtro de IP, usuario, ruta segura y reglas del archivo
  A->>Q: Crear trabajo (Queued)
  A-->>F: 202 Accepted + jobId + Location
  Q->>A: Proceso en segundo plano toma el trabajo (Running)
  A->>C: Esperar a que termine la copia
  A->>P: Subir el archivo (1 GB o más: bloques de 2 MB, 20 en paralelo)
  A->>P: Importar con «crear o reemplazar» en la carpeta del área
  P-->>A: Mismo informe, mismo ID y mismo enlace
  A->>C: Mover el archivo a la Papelera (prefijo de fecha)
  loop Hasta que termine
    F->>A: GET /publications/{jobId}
    A-->>F: 202 en curso o 200 terminado
  end
```

### 13.4 Estados de un trabajo (UML)

```mermaid
stateDiagram-v2
  [*] --> Queued: Solicitud aceptada (202)
  Queued --> Running: El proceso en segundo plano lo toma
  Running --> Succeeded: Informe importado en Power BI
  Running --> Failed: Error con código (p. ej. ImportFailed)
  Running --> Queued: El servicio se reinició a mitad del trabajo
  Succeeded --> [*]
  Failed --> [*]
```

Una solicitud repetida del mismo archivo, mientras su trabajo sigue activo, devuelve el mismo trabajo (`isDuplicate: true`).

### 13.5 Despliegue

La API y la puerta de enlace están en el mismo servidor Windows. El Programador de tareas inicia la API con el equipo y un monitor la reinicia si deja de responder.

```mermaid
flowchart TB
  subgraph CLOUD["Nube de Microsoft"]
    PA["Power Automate"]
    AZ["Servicio de la puerta de enlace en Azure"]
    M["Graph · Power BI · Fabric · Entra ID"]
  end
  subgraph LAN["Red interna"]
    subgraph SRV["Servidor Windows"]
      TS["Programador de tareas<br/>tarea PbixWebPublisher + monitor"]
      API["API PbixWebPublisher<br/>cuenta local sin privilegios · :8443"]
      GW["Puerta de enlace de datos local<br/>servicio PBIEgwService"]
      FW["Firewall de Windows<br/>solo IP autorizadas"]
      FS[("data · logs · .cache · .secrets")]
    end
    TI["Equipos de TI autorizados<br/>navegador, Postman (incluye VPN)"]
  end
  PA --> AZ
  GW -- "conexión saliente" --> AZ
  GW -- "HTTP local" --> API
  TS -- "inicia y vigila" --> API
  API --- FS
  API -- "HTTPS saliente" --> M
  TI -- "HTTP 8443" --> FW --> API
```

### 13.6 Organización del código

Arquitectura por capas (puertos y adaptadores): las reglas del negocio no dependen de Microsoft; si cambia una API externa, se ajusta solo su adaptador.

```mermaid
flowchart LR
  API["api<br/>Entrada HTTP: rutas, seguridad, portal"]
  APP["application<br/>Casos de uso: publicar, enlace, cola"]
  DOM["domain<br/>Reglas, modelos, errores, puertos"]
  INF["infrastructure<br/>Adaptadores: Graph, Power BI, SQLite, MSAL"]
  BOOT["main.py + config.py<br/>arman las piezas al arrancar"]
  API -- usa --> APP -- usa --> DOM
  INF -- implementa los puertos de --> DOM
  BOOT -.-> API
  BOOT -.-> INF
```

### 13.7 Tecnologías

| Pieza | Tecnología |
|---|---|
| Lenguaje y servidor web | Python 3.14, FastAPI, uvicorn |
| Identidad | MSAL (Microsoft Entra ID), sesiones delegadas con caché local |
| Datos locales | SQLite (cola de trabajos), JSON (configuración y registros) |
| Servicios de Microsoft | Microsoft Graph (SharePoint), API REST de Power BI y de Fabric (carpetas) |
| Ejecución | Programador de tareas de Windows, con monitor de salud |
| Documentación web | ReDoc y Swagger UI incluidos en el paquete, sin dependencias de internet |

Las versiones exactas están en `requirements.txt` y en la sección «Stack técnico» del portal `/docs`.

## 14. Riesgos y cómo se tratan

| Riesgo | Impacto | Tratamiento |
|---|---|---|
| Microsoft cambia la forma interna de «Publicar en la web» (no está documentada) | No se generan enlaces nuevos; la publicación sigue funcionando. | La secuencia está aislada y es configurable (`portalRecipe`); el servicio la verifica antes de usarla. |
| La sesión de la cuenta de servicio vence | No se publica hasta renovarla. | `/health` y el monitoreo diario lo avisan con el comando a ejecutar. |
| La API de carpetas de Fabric cambia (versión preliminar) | Podría fallar la ubicación en carpetas. | Aislada en su adaptador; validar en cada actualización. |
| Un enlace público se comparte más de lo previsto | Información visible en internet. | Aprobación de TI, lista blanca, política desactivada por defecto y registro de cada enlace. |
| Falla el servidor | El servicio no está disponible. | Reinicio automático; reinstalación con la guía de despliegue. |
| Un informe tiene duplicados creados desde SharePoint | La actualización desde la carpeta compartida se rechaza: Power BI no sabe cuál reemplazar. | El mensaje lo explica; se eliminan los duplicados y cada informe se publica siempre por la misma vía. |
| La Papelera de la carpeta compartida ocupa disco | Archivos de hasta ~2 GB se guardan 90 días. | Ubicación y días de retención configurables (`sharedFolder`); se vacía sola. |

---

## Anexo · Guion para exponer en cinco minutos

| Momento | Qué mostrar | Qué decir |
|---|---|---|
| **1. El problema** · 45 s | Imagen «Hoy y con PbixWebPublisher» | «Hoy publicar un informe depende de quién tiene el archivo, los permisos y el tiempo. Cada informe termina en un lugar distinto y no sabemos qué enlaces públicos existen.» |
| **2. La idea** · 45 s | Portada o reglas de la sección 2 | «El analista guarda su informe en SharePoint y lo pide con un clic. El servicio lo publica siempre en el mismo lugar, ordenado por áreas.» |
| **3. El viaje** · 1 min | Imagen de los cuatro pasos | «Solo el primer paso lo hace una persona. Luego el servicio toma el archivo, lo publica y deja constancia. Si algo falla, dice por qué.» |
| **4. La espera** · 45 s | Imagen de la fila del banco | «Recibes un ticket al instante y el servicio atiende por turnos. Nadie se queda esperando y nadie pierde su lugar.» |
| **5. El control** · 1 min | Imágenes del enlace público y de seguridad | «Compartir en internet es otra decisión: se pide aparte y TI lo aprueba. Todo queda registrado y solo entran equipos autorizados.» |
| **6. El cierre** · 45 s | Imagen de alcance | «El servicio queda instalado y probado. Lo siguiente es construir los flujos de cada área para empezar a usarlo.» |

> [!TIP]
> **Si solo tienes 30 segundos:** «PbixWebPublisher publica nuestros informes de Power BI de forma automática: se guardan en SharePoint, se piden con un clic y llegan siempre al mismo lugar, ordenados por área. Compartir en internet requiere aprobación de TI y todo queda registrado.»

---

Guías relacionadas: [Despliegue](20_MAN_despliegue.md) · [Operación](21_MAN_operacion.md) · [Referencia de la API](30_REF_api.md) · [Colección de Postman](31_MAN_coleccion-postman.md) · [Conector personalizado](32_MAN_conector-personalizado.md)
