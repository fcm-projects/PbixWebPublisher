<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/png/pwp-lockup-inverse-1600.png">
    <img src="brand/png/pwp-lockup-1600.png" alt="PbixWebPublisher" width="420">
  </picture>
</p>

<p align="center">
  <strong>Publica en Power BI archivos <code>.pbix</code> de SharePoint o de una carpeta compartida y administra sus enlaces de «Publicar en la web» con una API REST.</strong><br>
  Pensada para usarse desde Power Automate y Power Apps mediante un conector personalizado.
</p>

<p align="center">
  <a href="README.en.md">Read in English</a> ·
  <a href="docs/README.md">Documentación</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

---

## Por qué

Publicar un informe en el área de trabajo de la organización y, cuando corresponde, crear su enlace público suele ser manual. Alguien importa el `.pbix`, lo ubica en la carpeta correcta y repite el proceso con cada versión. El enlace se crea a mano, sin registro de quién lo pidió. Los archivos grandes, además, no pueden pasar por Power Automate por su límite de tamaño de mensaje.

PbixWebPublisher es un servicio interno que hace ese trabajo:

1. El analista guarda su `.pbix` en la carpeta de su área en una biblioteca de SharePoint.
2. Un flujo (o una aplicación) pide la publicación enviando **solo una referencia** al archivo.
3. Power BI importa el archivo directamente desde SharePoint en un área de trabajo central, en una carpeta que replica la del área. El servicio escribe el resultado en el propio archivo.
4. Para **actualizar** un informe sin duplicarlo, el archivo se copia en una carpeta compartida del servidor: el servicio lo sube con «crear o reemplazar», el informe conserva su ID y su enlace público, y el archivo pasa a una Papelera.
5. El enlace público se pide **por separado**, para que pase por una aprobación propia. El servicio lo crea, o reutiliza el existente, y lo registra.

## Funciones

- **API asíncrona** (`202 Accepted` + `Location` + `Retry-After`) con cola de trabajos persistente en SQLite, que sobrevive a reinicios.
- **Dos modos de publicación:** desde SharePoint, Power BI importa el archivo sin que pase por el servidor; desde la carpeta compartida, el servicio lo sube y **reemplaza** el informe existente, conservando su ID y su enlace público.
- **Archivos grandes:** hasta 10 GB y nunca por Power Automate. Desde la carpeta compartida, los de 1 GB o más se suben por bloques de 2 MB, 20 en paralelo, como el portal de Power BI.
- **Aviso de duplicados:** si ya existía un informe con el mismo nombre, el resultado lo indica (`duplicateCreated`, `existingReportIds` y `notice`).
- **Papelera:** los archivos publicados desde la carpeta compartida se mueven a `Papelera` con la fecha y hora delante del nombre y se borran solos a los 90 días (configurable).
- **Un área de trabajo central y una carpeta por área**, con protección contra nombres repetidos entre áreas.
- **Enlaces públicos a pedido:** lista blanca de informes, desactivados por defecto, reemplazo automático de enlaces eliminados en Power BI.
- **Resultados en SharePoint:** columnas de estado en el archivo y listas opcionales de historial y de enlaces.
- **Conector personalizado** (OpenAPI 2.0) que funciona a través de la puerta de enlace de datos local, con autenticación básica.
- **Seguridad:** lista de IP autorizadas (también en el Firewall de Windows mediante un script), contraseñas con hash PBKDF2 que se rotan sin reiniciar, secretos ocultos en el log y en los errores.
- **Funciona sola en Windows:** tarea del Programador de tareas más un monitor de salud, log con rotación, `/health` con el estado de las sesiones.
- **Portal de documentación incluido** (`/docs`): estado en vivo, primeros pasos, arquitectura interactiva, referencia ReDoc y consola Swagger UI, sin depender de internet y con una política de contenido estricta.
- **Todo lo que cambia vive en `config.json`**, validado al arrancar.

## Cómo funciona

```mermaid
flowchart LR
  F["Flujo de Power Automate"] --> C["Conector personalizado"] --> G["Puerta de enlace de datos local"]
  G -- "HTTP (local)" --> API["API PbixWebPublisher<br/>servidor Windows"]
  CF["Carpeta compartida<br/>del servidor"] -- "sube y reemplaza" --> API
  API -- "lee y actualiza columnas" --> SP["SharePoint (Graph)"]
  API -- "importa o sube en la carpeta del área" --> PBI["Power BI / Fabric"]
  SP -. "Power BI importa el .pbix" .-> PBI
  API -- "crea o reutiliza el enlace" --> POR["Portal de Power BI<br/>Publicar en la web"]
  API -- "tokens (MSAL)" --> E["Microsoft Entra ID"]
```

| Método y ruta | Uso |
|---|---|
| `POST /api/v1/sharepoint-imports` | Importar un archivo de SharePoint en el área de trabajo → `202` con un trabajo |
| `POST /api/v1/shared-folder-uploads` | Subir un archivo de la carpeta compartida; reemplaza el informe si existe → `202` con un trabajo |
| `GET /api/v1/publications/{jobId}` | Estado del trabajo (`Queued`, `Running`, `Succeeded`, `Failed`) |
| `GET /api/v1/publications/{jobId}/operation` | Consulta asíncrona que usa Power Automate |
| `GET /api/v1/publications` | Trabajos recientes |
| `POST /api/v1/public-links` | Crear o reutilizar el enlace público de un archivo de SharePoint publicado |
| `POST /api/v1/public-links/{reportId}` | Crear o reutilizar el enlace público por ID de informe (lo publicado desde la carpeta) |
| `GET /api/v1/public-links/{reportId}` | Enlace registrado de un informe |
| `GET /api/v1/health` | Estado del servicio y de sus sesiones (sin autenticación) |

## Inicio rápido

Requisitos: Windows 10/11 o Windows Server 2016+, Python 3.13 o 3.14 (64 bits), un registro de aplicación en Microsoft Entra ID con permisos delegados de Power BI y Graph, una cuenta de servicio y un área de trabajo de Power BI (PPU o Premium para archivos de 1 GB o más).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json      # completar inquilino, aplicación, área de trabajo, SharePoint y, si se usa, sharedFolder.path
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json check-config
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json user set --user conector --generate
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json login
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json serve
```

Luego abre `http://127.0.0.1:8443/docs`. Para dejarla en segundo plano, registra la tarea con `deploy\PbixWebPublisherTask.ps1 -Action Install`. El procedimiento completo está en la [guía de despliegue](docs/guias/20_MAN_despliegue.md).

## Sobre «Publicar en la web»

Power BI no tiene una API oficial para crear códigos de «Publicar en la web». PbixWebPublisher reproduce las llamadas que hace el portal de Power BI, aisladas en `portalRecipe` y totalmente configurables. Es un uso **no soportado por Microsoft** y puede dejar de funcionar sin aviso; si ocurre, la publicación en el área de trabajo no se afecta. Un enlace público expone datos a cualquiera en internet, por eso la función viene **desactivada** (`policy.publicLinksEnabled: false`, `portalRecipe.enabled: false`). Actívala solo para informes aprobados y según las políticas de tu organización.

## Documentación

| Guía | Contenido |
|---|---|
| [Propuesta y alcance](docs/guias/10_PRO_propuesta-y-alcance.md) | Problema, solución, alcance, diagramas C4 y UML, seguridad y riesgos |
| [Despliegue](docs/guias/20_MAN_despliegue.md) | Microsoft 365, instalación, segundo plano y acceso por red |
| [Operación](docs/guias/21_MAN_operacion.md) | Estado, sesiones, usuarios, control de acceso, monitoreo y problemas |
| [Referencia de la API](docs/guias/30_REF_api.md) | Operaciones, campos, errores, SharePoint, configuración y comandos |
| [Colección de Postman](docs/guias/31_MAN_coleccion-postman.md) | Pruebas manuales paso a paso |
| [Conector personalizado](docs/guias/32_MAN_conector-personalizado.md) | Crear y usar el conector de Power Automate |

## Estructura

```
src/pbixpublisher/   dominio, aplicación, infraestructura (Graph, Power BI, Fabric, SQLite, MSAL), api, main.py
deploy/              Scripts del Programador de tareas y del acceso por red (PowerShell)
connector/           Definición del conector personalizado (OpenAPI 2.0) e ícono
postman/             Colección de Postman
tests/               Pruebas unitarias y de punta a punta (sin llamadas a servicios reales)
docs/                Guías y horas de la implementación
brand/               Archivos fuente del logo
```

## Pruebas

```powershell
$env:PYTHONPATH = "src;tests"
python -m unittest discover -s tests -v
```

La suite no usa internet: corre contra un simulador que reproduce las respuestas de Power BI, SharePoint y el portal.

## Contribuir

Se aceptan *issues* y *pull requests*. Revisa [CONTRIBUTING.md](CONTRIBUTING.md) y, para reportes de seguridad, [SECURITY.md](SECURITY.md).

## Licencia

Copyright 2026 Fabrizio Chipana Mariano ([fcm-projects](https://github.com/fcm-projects)). Bajo la [Licencia Apache 2.0](LICENSE). Los componentes de terceros incluidos se detallan en [NOTICE](NOTICE).

Power BI, SharePoint, Power Automate, Power Apps, Microsoft Entra ID y Fabric son marcas de Microsoft. Este proyecto no está afiliado a Microsoft ni cuenta con su respaldo.
