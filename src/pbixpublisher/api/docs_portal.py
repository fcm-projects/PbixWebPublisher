"""Portal de documentación web de la API (api.enableDocs).

- /docs             Inicio: guía para empezar, ciclo de una publicación, operaciones, errores y glosario.
- /docs/referencia  Referencia de solo lectura (ReDoc) generada desde /openapi.json.
- /docs/consola     Consola interactiva (Swagger UI) para ejecutar llamadas reales con usuario y contraseña.
- /docs/assets/...  Estilos, logo y visores. Todo se sirve desde el paquete: no depende de internet ni de CDN.
- /docs/site.json   Datos de esta instalación tomados de config.json (hoy, el nombre de la biblioteca). Las páginas no
                    traen nombres propios: los completan con este archivo, así sirven para cualquier despliegue.
                    No publica el servidor, el dominio ni el sitio de SharePoint.

Las páginas no piden contraseña (como /health); el filtro de IP sí se aplica, igual que al resto de la API.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

ASSETS_DIR = Path(__file__).resolve().parent / "docs_assets"
PAGES = {"/docs": "index.html", "/docs/referencia": "referencia.html", "/docs/consola": "consola.html"}
# Las páginas solo cargan recursos del propio servidor: si un visor intentara traer algo de internet
# (p. ej. el logo de marca de ReDoc), el navegador lo bloquea. Así el portal funciona sin conexión externa.
CONTENT_SECURITY_POLICY = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                           "script-src 'self' 'unsafe-inline'; worker-src 'self' blob:; connect-src 'self'; "
                           "font-src 'self' data:; base-uri 'self'; form-action 'self'; frame-ancestors 'self'")
PAGE_HEADERS = {"Cache-Control": "no-cache", "Content-Security-Policy": CONTENT_SECURITY_POLICY,
                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}


def _pageHandler(fileName: str):
    """Sin parámetros: la ruta del archivo es fija y no se puede alterar desde la solicitud."""
    def page() -> FileResponse:
        return FileResponse(ASSETS_DIR / fileName, media_type="text/html; charset=utf-8", headers=PAGE_HEADERS)
    return page


def buildSiteProfile(libraryName: str | None) -> dict[str, str]:
    """Solo datos que ya conoce quien usa la API; nada de secretos, cuentas, servidores, dominios ni identificadores."""
    return {"libraryName": libraryName} if libraryName else {}


def _profileHandler(profile: dict[str, str]):
    def siteProfile() -> JSONResponse:
        return JSONResponse(profile, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})
    return siteProfile


def _redirectHandler(target: str, statusCode: int):
    def redirect() -> RedirectResponse:
        return RedirectResponse(target, status_code=statusCode)
    return redirect


def mountDocsPortal(app: FastAPI, siteProfile: dict[str, str] | None = None) -> None:
    app.mount("/docs/assets", StaticFiles(directory=ASSETS_DIR), name="docs-assets")
    app.add_api_route("/docs/site.json", _profileHandler(dict(siteProfile or {})), methods=["GET"], include_in_schema=False)
    for route, fileName in PAGES.items():
        app.add_api_route(route, _pageHandler(fileName), methods=["GET"], include_in_schema=False)
        app.add_api_route(f"{route}/", _redirectHandler(route, 308), methods=["GET"], include_in_schema=False)
    app.add_api_route("/", _redirectHandler("/docs", 307), methods=["GET"], include_in_schema=False)
