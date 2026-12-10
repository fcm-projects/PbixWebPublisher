# Changelog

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
