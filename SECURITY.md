# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x | Yes |

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately through GitHub's
[security advisories](../../security/advisories/new) for this repository. Include the affected version, the
steps to reproduce and the impact you observed. You will get an acknowledgement within a few days.

## Deployment recommendations

- Keep `api.host` at `127.0.0.1` unless other machines must call the API. When exposing it, restrict client IPs
  with `deploy/PbixWebPublisherAccess.ps1` (API allow-list and Windows Firewall) and prefer HTTPS
  (`api.sslCertFile`, `api.sslKeyFile`): Basic credentials travel unencrypted over plain HTTP.
- Run the service with a dedicated local account without administrator rights, and restrict `.secrets` and `.cache`
  to Administrators, SYSTEM and that account.
- Create one Basic user per consumer and rotate passwords with `user set --generate`; revoke with `user remove`.
- Never commit `config.json`, `.secrets/`, `.cache/`, `data/` or `logs/` (they are listed in `.gitignore`).
- "Publish to web" links are visible to anyone on the internet. Keep `policy.publicLinksEnabled` disabled unless
  your organization approves it, and maintain `policy.allowedReportNames`.
