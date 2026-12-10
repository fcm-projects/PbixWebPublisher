# Contributing

Thanks for your interest in PbixWebPublisher. Issues and pull requests are welcome in English or Spanish.

## Before you start

- Search the existing issues first. For security problems, follow [SECURITY.md](SECURITY.md) instead of opening an issue.
- For larger changes, open an issue to agree on the approach before writing code.

## Development setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH = "src;tests"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The test suite runs offline against a simulator of Power BI, SharePoint and the portal; it must pass before a pull request is merged.

## Guidelines

- Keep the layered structure: business rules in `domain`, use cases in `application`, external services in `infrastructure`, HTTP in `api`.
- Anything that may change (endpoints of the portal recipe, timeouts, texts) belongs in `config.json`, validated at startup, not in code.
- Never commit `config.json`, `.secrets/`, `.cache/`, `data/`, `logs/`, real tenant or workspace IDs, e-mails or IP addresses. Use the fictitious values of `config.example.json`.
- Add or update tests for every behavior change, and update the guides in `docs/guias/` when the behavior visible to operators changes.
- Code identifiers in English (camelCase / PascalCase); user-facing messages and guides in Spanish.

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
