# Changelog

## 1.0.0 (update, 2026-12-14)

The version number stays at 1.0.0; this update changes how files reach Power BI.

- **Two publishing modes, one endpoint each.** `POST /api/v1/sharepoint-imports` (replaces `POST /api/v1/publications`):
  Power BI imports the file straight from SharePoint, so the server no longer downloads or uploads it (1.8 GB in
  about 2.5 minutes). `POST /api/v1/shared-folder-uploads`: the service uploads a file copied to a shared folder on
  the server with "create or overwrite", so an existing report keeps its ID and public link.
- **Parallel block upload** for shared-folder files of 1 GB or more: 2 MB blocks, 20 at a time, like the Power BI
  portal (1.8 GB in 4.6 minutes).
- **Recycle folder:** published shared-folder files move to `Papelera` with a timestamp prefix and are deleted after
  `sharedFolder.trashRetentionDays` (90 by default).
- **Duplicate notice:** job results include `duplicateCreated`, `existingReportIds` and `notice` when a report with
  the same name already existed.
- `POST /api/v1/public-links/{reportId}` creates or reuses a public link by report ID.
- Optional mirroring of SharePoint subfolders in Power BI (`sharepoint.mirrorSubfolders`) and files up to 10 GB.
- Postman collection organized by task, with one subfolder per mode.
- Breaking change: `POST /api/v1/publications` was renamed; update custom connectors and flows
  (*Import a .pbix from SharePoint*).

## 1.0.0

First public release.

- REST API to publish `.pbix` files stored in SharePoint into a single Power BI workspace, one folder per area.
- Separate endpoint to create or reuse "Publish to web" links, with allow-list, registry and replacement of links
  deleted in Power BI (disabled by default).
- Persistent job queue (SQLite) with parallel lanes for normal and large files and per-model locking.
- Chunked upload for files of 1 GB or more.
- Basic, Microsoft Entra ID and API key authentication; IP allow-list reloaded without restart.
- Windows Task Scheduler integration with health monitor, rotating logs and `/health` with session status.
- Power Platform custom connector definition and Postman collection.
- Built-in documentation portal (`/docs`, ReDoc reference and Swagger UI console) served offline.
