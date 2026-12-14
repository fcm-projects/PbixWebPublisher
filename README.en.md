<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/png/pwp-lockup-inverse-1600.png">
    <img src="brand/png/pwp-lockup-1600.png" alt="PbixWebPublisher" width="420">
  </picture>
</p>

<p align="center">
  <strong>Publish Power BI <code>.pbix</code> files from SharePoint or a shared folder and manage their "Publish to web" links through a REST API.</strong><br>
  Built to be called from Power Automate and Power Apps through a custom connector.
</p>

<p align="center">
  <a href="README.md">Leer en español</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

---

## Why

Publishing a report to the organization's workspace, and creating its public link when it is allowed, is usually manual work: someone imports the `.pbix`, places it in the right folder, repeats it for every new version and creates the link by hand, with no record of who asked for it. Large files cannot go through Power Automate at all, because of its message size limit.

PbixWebPublisher is an internal service that does that work:

1. An analyst saves the `.pbix` in their area's folder of a SharePoint library.
2. A flow (or an app) asks for the publication by sending **only a reference** to the file.
3. Power BI imports the file straight from SharePoint into a central workspace, in a folder that mirrors the area, and the service writes the result back to the file.
4. To **update** a report without duplicating it, the file is copied to a shared folder on the server: the service uploads it with "create or overwrite", the report keeps its ID and public link, and the file is moved to a recycle folder.
5. The public link is requested **separately**, so it can go through its own approval. The service creates it, or reuses the existing one, and records it.

## Features

- **Asynchronous API** (`202 Accepted` + `Location` + `Retry-After`) with a persistent SQLite job queue that survives restarts.
- **Two publishing modes:** from SharePoint, Power BI imports the file without it passing through the server; from the shared folder, the service uploads it and **overwrites** the existing report, keeping its ID and public link.
- **Large files:** up to 10 GB and never through Power Automate. From the shared folder, files of 1 GB or more are uploaded in 2 MB blocks, 20 in parallel, like the Power BI portal.
- **Duplicate notice:** if a report with the same name already existed, the result says so (`duplicateCreated`, `existingReportIds` and `notice`).
- **Recycle folder:** files published from the shared folder are moved to `Papelera` with a timestamp prefix and deleted automatically after 90 days (configurable).
- **One central workspace, one folder per area**, with name-collision protection across areas.
- **Public links on demand:** allow-list of reports, disabled by default, automatic replacement of links deleted in Power BI.
- **Results in SharePoint:** status columns on the file, optional history and link registry lists.
- **Custom connector** (OpenAPI 2.0) that works through the on-premises data gateway, with Basic authentication.
- **Security:** IP allow-list (also enforced by a Windows Firewall helper script), PBKDF2 password hashes rotated without restarts, secrets masked in logs and errors.
- **Runs unattended on Windows:** Task Scheduler task plus a health monitor, rotating logs, `/health` with session status.
- **Built-in documentation portal** (`/docs`): live status, getting started, interactive architecture, ReDoc reference and Swagger UI console, served offline with a strict Content Security Policy.
- **Everything that changes lives in `config.json`**, validated at startup.

## How it works

```mermaid
flowchart LR
  F["Power Automate flow"] --> C["Custom connector"] --> G["On-premises data gateway"]
  G -- "HTTP (local)" --> API["PbixWebPublisher API<br/>Windows server"]
  CF["Shared folder<br/>on the server"] -- "upload and overwrite" --> API
  API -- "reads and updates columns" --> SP["SharePoint (Graph)"]
  API -- "import or upload into area folder" --> PBI["Power BI / Fabric"]
  SP -. "Power BI imports the .pbix" .-> PBI
  API -- "create or reuse link" --> POR["Power BI portal<br/>Publish to web"]
  API -- "tokens (MSAL)" --> E["Microsoft Entra ID"]
```

| Method and path | Use |
|---|---|
| `POST /api/v1/sharepoint-imports` | Import a SharePoint file into the workspace → `202` with a job |
| `POST /api/v1/shared-folder-uploads` | Upload a file from the shared folder; overwrites the report if it exists → `202` with a job |
| `GET /api/v1/publications/{jobId}` | Job status (`Queued`, `Running`, `Succeeded`, `Failed`) |
| `GET /api/v1/publications/{jobId}/operation` | Async polling endpoint used by Power Automate |
| `GET /api/v1/publications` | Recent jobs |
| `POST /api/v1/public-links` | Create or reuse the public link of a published SharePoint file |
| `POST /api/v1/public-links/{reportId}` | Create or reuse the public link by report ID (for shared-folder publications) |
| `GET /api/v1/public-links/{reportId}` | Registered link of a report |
| `GET /api/v1/health` | Service and session status (no authentication) |

## Quick start

Requirements: Windows 10/11 or Windows Server 2016+, Python 3.13 or 3.14 (64-bit), a Microsoft Entra ID app registration with delegated Power BI and Graph permissions, a service account and a Power BI workspace (PPU or Premium for files of 1 GB or more).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json      # fill in tenant, app, workspace, SharePoint and, if used, sharedFolder.path
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json check-config
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json user set --user connector --generate
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json login
.\.venv\Scripts\python.exe -m pbixpublisher --config config.json serve
```

Then open `http://127.0.0.1:8443/docs`. To run it in the background, register the scheduled task with `deploy\PbixWebPublisherTask.ps1 -Action Install`. The full procedure is in the [deployment guide](docs/guias/20_MAN_despliegue.md).

## About "Publish to web"

Power BI has no official API to create "Publish to web" embed codes. PbixWebPublisher replays the calls that the Power BI portal makes. They are isolated in `portalRecipe` and fully configurable. This is **not supported by Microsoft** and may stop working without notice; if it does, publishing to the workspace is not affected. Public links expose data to anyone on the internet, so the feature is **disabled by default** (`policy.publicLinksEnabled: false`, `portalRecipe.enabled: false`). Enable it only for approved reports and in line with your organization's policies.

## Documentation

The guides are in Spanish, the language the project was built in:

| Guide | Contents |
|---|---|
| [Proposal and scope](docs/guias/10_PRO_propuesta-y-alcance.md) | Problem, solution, scope, C4/UML architecture diagrams, security, risks |
| [Deployment](docs/guias/20_MAN_despliegue.md) | Microsoft 365 setup, installation, background execution, network access |
| [Operations](docs/guias/21_MAN_operacion.md) | Status, sessions, users, access control, monitoring, troubleshooting |
| [API reference](docs/guias/30_REF_api.md) | Operations, fields, errors, SharePoint, configuration, commands |
| [Postman collection](docs/guias/31_MAN_coleccion-postman.md) | Step-by-step manual testing |
| [Custom connector](docs/guias/32_MAN_conector-personalizado.md) | Create and use the Power Automate connector |

## Project layout

```
src/pbixpublisher/   domain, application, infrastructure (Graph, Power BI, Fabric, SQLite, MSAL), api, main.py
deploy/              Task Scheduler and network access scripts (PowerShell)
connector/           Custom connector definition (OpenAPI 2.0) and icon
postman/             Postman collection
tests/               Unit and end-to-end tests (no calls to real services)
docs/                Guides and implementation hours
brand/               Logo sources
```

## Tests

```powershell
$env:PYTHONPATH = "src;tests"
python -m unittest discover -s tests -v
```

The suite runs offline against a simulator that reproduces the responses of Power BI, SharePoint and the portal.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and, for security reports, [SECURITY.md](SECURITY.md).

## License

Copyright 2026 Fabrizio Chipana Mariano ([fcm-projects](https://github.com/fcm-projects)). Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for bundled third-party components.

Power BI, SharePoint, Power Automate, Power Apps, Microsoft Entra ID and Fabric are trademarks of Microsoft. This project is not affiliated with or endorsed by Microsoft.
