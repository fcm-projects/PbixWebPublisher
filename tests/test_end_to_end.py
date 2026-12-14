"""Prueba de punta a punta con los componentes reales de la API.

Se usa la composición real (Container, FastAPI, SQLite, adaptadores de SharePoint, Power BI,
Fabric y la receta del portal de config.example.json). Solo se reemplaza la red: un simulador
responde como Microsoft Graph, la API de Power BI, la API de Fabric y el portal, con las formas
de respuesta observadas en las pruebas reales del 04 y 07/12/2026 (HAR del portal incluidos).
"""
from __future__ import annotations

import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

import requests
from fastapi.testclient import TestClient

from pbixpublisher.config import loadSettings
from pbixpublisher.infrastructure.powerbi.embed_link_codec import decodePublicUrl
from pbixpublisher.infrastructure.powerbi.sharepoint_import_publisher import CLUSTER_DISCOVERY_URL
from pbixpublisher.main import Container

ROOT = Path(__file__).resolve().parents[1]
TENANT = "aaaaaaaa-1111-4111-8111-111111111111"
WORKSPACE = "bbbbbbbb-2222-4222-8222-222222222222"
GRAPH = "https://graph.microsoft.com/v1.0"
POWER_BI = "https://api.powerbi.com/v1.0/myorg"
FABRIC = "https://api.fabric.microsoft.com/v1"
PORTAL = "https://wabi-south-central-us-redirect.analysis.windows.net"
SITE_URL = "https://contoso.sharepoint.com/sites/BI"
PORTAL_BUILD = "13.0.29001.77"
ALLOWED_REPORT = "Prueba Publish Web"


class SimulatedMicrosoftCloud:
    """Estado mínimo de SharePoint, Power BI, Fabric y el portal, con registro de llamadas."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.calls: list[tuple[str, str]] = []
        self.files = {  # listItemId -> (driveItem, fields, contenido)
            6: self._file("item-6", f"{ALLOWED_REPORT}.pbix", "Comercial", "6"),
            7: self._file("item-7", "Sin Publicar.pbix", "Comercial", "7"),
            8: self._file("item-8", "Informe Interno.pbix", "Finanzas", "8"),
            9: self._file("item-9", "Ventas Diarias.pbix", "Comercial", "9"),
        }
        self.reports: dict[str, dict] = {}       # reportId -> {name, folderId}
        self.folders: list[dict] = []
        self.embedCodes: dict[str, list[dict]] = {}  # reportId -> códigos del portal
        self.portalPostBodies: list[dict] = []
        self.portalFailure: int | None = None
        self.linkItems: list[dict] = []           # lista "Enlaces Publicos Power BI"
        self.historyItems: list[dict] = []        # lista "Historial Publicaciones Power BI"
        self.importCount = 0
        self.packages: dict[str, str] = {}       # paquete -> informe (importación desde SharePoint)

    @staticmethod
    def _file(itemId, name, folder, listItemId):
        driveItem = {"id": itemId, "name": name, "size": 2048, "cTag": f"\"c:{{{itemId}}},1\"",
                     "webUrl": f"https://contoso.sharepoint.com/sites/BI/Reportes%20PBIX/{folder}/{name}",
                     "file": {}, "parentReference": {"driveId": "drive-1", "path": f"/drives/drive-1/root:/{folder}"}}
        return driveItem, {"id": listItemId}, b"PK\x03\x04 contenido pbix de prueba"

    # ----------------------------------------------------------------- transporte
    def handle(self, method, url, params=None, json=None, data=None, headers=None, **kwargs):
        with self.lock:
            self.calls.append((method, url))
            status, payload, content = self.route(method, url, params or {}, json, headers or {})
        response = requests.Response()
        response.status_code = status
        response.url = url
        response._content = content if content is not None else (
            b"" if payload is None else __import__("json").dumps(payload).encode())
        response._content_consumed = True
        response.raw = io.BytesIO(response._content)
        response.headers["Content-Type"] = "application/json"
        return response

    def route(self, method, url, params, body, headers):
        parsed = urlparse(url)
        path = unquote(parsed.path)
        query = {key: values[0] for key, values in parse_qs(parsed.query).items()} | params
        if url.startswith(GRAPH):
            return self.graph(method, path.removeprefix("/v1.0"), query, body)
        if url.startswith(POWER_BI):
            return self.powerBi(method, path.removeprefix("/v1.0/myorg"), query)
        if url.startswith(FABRIC):
            return self.fabric(method, path.removeprefix("/v1"), query, body)
        if url == CLUSTER_DISCOVERY_URL:
            return 200, {"FixedClusterUri": PORTAL + "/", "DynamicClusterUri": PORTAL + "/"}, None
        if url.startswith(PORTAL + "/powerbi/"):  # importación desde SharePoint (API interna del portal)
            return self.sharePointImport(method, path, query, body, headers)
        if url.startswith(PORTAL):
            return self.portal(method, path, body, headers)
        if url.startswith("https://app.powerbi.com/view"):  # página pública: publica la versión vigente
            return 200, None, (f"<html><script>powerbi.build = '{PORTAL_BUILD}';</script></html>").encode()
        raise AssertionError(f"Host inesperado: {method} {url}")

    # ------------------------------------------------------------ Microsoft Graph
    def graph(self, method, path, query, body):
        if path == "/sites/contoso.sharepoint.com:/sites/BI":
            return 200, {"id": "site-1"}, None
        if path == "/sites/site-1/drives":
            return 200, {"value": [{"id": "drive-1", "name": "Reportes PBIX",
                                    "webUrl": "https://contoso.sharepoint.com/sites/BI/Reportes%20PBIX"}]}, None
        if path == "/sites/site-1/lists":
            return 200, {"value": [{"id": "list-lib", "displayName": "Reportes PBIX", "name": "Reportes PBIX"},
                                   {"id": "list-links", "displayName": "Enlaces Publicos Power BI"},
                                   {"id": "list-hist", "displayName": "Historial Publicaciones Power BI"}]}, None
        if path.startswith("/sites/site-1/lists/list-lib/items/"):
            listItemId, resource = path.split("/")[-2:]
            entry = self.files.get(int(listItemId))
            if entry is None:
                return 404, {"error": {"code": "itemNotFound"}}, None
            driveItem, fields, _ = entry
            if resource == "fields":
                return 200, dict(fields), None
            return 200, {**driveItem, "parentReference": {"driveId": "drive-1"}}, None  # vía listItem no trae la ruta
        if path.startswith("/drives/drive-1/root:/"):
            relative = path.removeprefix("/drives/drive-1/root:/")
            entry = next((e for e in self.files.values()
                          if e[0]["parentReference"]["path"].endswith(":/" + relative.rsplit("/", 1)[0])
                          and e[0]["name"] == relative.rsplit("/", 1)[-1]), None)
            if entry is None:
                return 404, {"error": {"code": "itemNotFound"}}, None
            return 200, {**entry[0], "listItem": {"fields": dict(entry[1])}}, None
        if path.startswith("/drives/drive-1/items/"):
            parts = path.split("/")
            entry = next((e for e in self.files.values() if e[0]["id"] == parts[4]), None)
            if entry is None:
                return 404, {"error": {"code": "itemNotFound"}}, None
            driveItem, fields, content = entry
            if path.endswith("/listItem/fields") and method == "PATCH":
                fields.update(body)
                return 200, dict(fields), None
            if path.endswith("/content"):
                return 200, None, content
            return 200, driveItem, None
        if path == "/sites/site-1/lists/list-links/items":
            if method == "POST":
                self.linkItems.append(body["fields"])
                return 201, {"id": str(len(self.linkItems))}, None
            wanted = query["$filter"].split("'")[1]
            matches = [{"id": str(index + 1), "fields": item}
                       for index, item in enumerate(self.linkItems) if item["ReportId"] == wanted]
            return 200, {"value": matches[:1]}, None
        if path.startswith("/sites/site-1/lists/list-links/items/") and method == "PATCH":
            self.linkItems[int(path.split("/")[-2]) - 1].update(body)
            return 200, {}, None
        if path == "/sites/site-1/lists/list-hist/items" and method == "POST":
            self.historyItems.append(body["fields"])
            return 201, {"id": str(len(self.historyItems))}, None
        raise AssertionError(f"Graph inesperado: {method} {path}")

    # --------------------------------------------------------------- Power BI
    def powerBi(self, method, path, query):
        if method == "GET" and path.startswith(f"/groups/{WORKSPACE}/reports/"):
            reportId = path.rsplit("/", 1)[-1]
            report = self.reports.get(reportId)
            if report is None:
                return 404, {"error": {"code": "ItemNotFound"}}, None
            return 200, {"id": reportId, "name": report["name"], "datasetId": "ds-" + reportId[:8],
                         "webUrl": f"https://app.powerbi.com/groups/{WORKSPACE}/reports/{reportId}"}, None
        raise AssertionError(f"Power BI inesperado: {method} {path}")

    # ----------------------------------------------- importación desde SharePoint
    def sharePointImport(self, method, path, query, body, headers):
        assert headers.get("X-PowerBI-HostEnv") == "Power BI Web App"
        assert "application/json" in headers.get("Accept", ""), "sin Accept el clúster responde en XML"
        if method == "GET" and path == "/powerbi/metadata/groupmetadata/":
            assert query["folderObjectId"] == WORKSPACE
            subfolders = [{"id": str(100 + index), "objectId": folder["id"], "folderId": "2317776"}
                          for index, folder in enumerate(self.folders)]
            return 200, {"subfolders": subfolders, "reports": [], "models": [], "packages": []}, None
        if method == "POST" and path == "/powerbi/providers/pbi/configureWithUrl":
            assert (query["providerUrl"], query["listId"], query["storageProvider"]) == (SITE_URL, "list-lib", 3)
            entry = self.files[int(query["documentId"])]
            info = {"FolderObjectId": query["folderObjectId"], "DSID": "DS-EID", "Document": entry[0]["name"]}
            return 200, json.dumps(info), None  # el portal la devuelve como cadena JSON
        if method == "PUT" and path == "/powerbi/content/providers/7/configuration/":
            info = body["dataAccessInfo"]
            assert (info["isImportOperation"], info["ContentProviderIdOverride"], query["sourceType"]) == (True, 7, "Odsp")
            folder = next(f["id"] for i, f in enumerate(self.folders) if str(100 + i) == query.get("subfolderId"))
            self.importCount += 1
            reportId = f"0000000{len(self.reports) + 1}-0000-4000-8000-000000000000"  # siempre un informe nuevo
            self.reports[reportId] = {"name": info["Document"].rsplit(".", 1)[0], "folderId": folder}
            self.packages[str(self.importCount)] = reportId
            return 200, {"id": self.importCount}, None
        if method == "GET" and path.startswith("/powerbi/metadata/packages/"):
            return 200, {"reports": [{"objectId": self.packages[path.rsplit("/", 1)[-1]]}]}, None
        raise AssertionError(f"Importación inesperada: {method} {path}")

    # ------------------------------------------------------------------ Fabric
    def fabric(self, method, path, query, body):
        if path == f"/workspaces/{WORKSPACE}/folders":
            if method == "POST":
                folder = {"id": f"folder-{len(self.folders) + 1}", "displayName": body["displayName"]}
                self.folders.append(folder)
                return 201, folder, None
            return 200, {"value": self.folders}, None
        if path == f"/workspaces/{WORKSPACE}/items":
            itemType = query["type"]
            items = [{"id": rid, "type": itemType, "displayName": r["name"], "folderId": r["folderId"]}
                     for rid, r in self.reports.items()]
            return 200, {"value": items}, None
        raise AssertionError(f"Fabric inesperado: {method} {path}")

    # ------------------------------------------------------------------ portal
    def portal(self, method, path, body, headers):
        assert headers.get("X-PowerBI-HostEnv") == "Power BI Web App"
        assert headers.get("Authorization", "").startswith("Bearer ")
        prefix = f"/snapshots/embed/workspaces/{WORKSPACE}/reports/"
        if not path.startswith(prefix):
            raise AssertionError(f"Portal inesperado: {method} {path}")
        rest = path.removeprefix(prefix)
        if method == "GET" and rest.endswith("/interactive"):
            return 200, self.embedCodes.get(rest.removesuffix("/interactive"), []), None
        if method == "POST":
            if self.portalFailure:
                return self.portalFailure, {"error": {"code": "BadRequest"}}, None
            if not body["options"].get("version"):  # respuesta real del portal (07/12/2026)
                return 400, {"error": {"code": "BadRequest", "message": "Bad Request", "details": [
                    {"message": "The Version field is required.", "target": "snapshotRequest.Options.Version"}]}}, None
            self.portalPostBodies.append(body)
            key = f"99999999-8888-4888-8888-{len(self.portalPostBodies):012d}"
            code = {"id": 4000004, "reportId": 3000003, "objectId": key, "snapshotName": body["options"]["name"],
                    "embedType": 1, "disabled": None}  # forma real del POST (HAR 02)
            self.embedCodes.setdefault(rest, []).append({**code, "disabled": False})
            return 200, code, None
        raise AssertionError(f"Portal inesperado: {method} {path}")

    def portalCalls(self):
        """Llamadas a la receta de enlaces públicos (sin contar la importación desde SharePoint)."""
        return [call for call in self.calls if call[1].startswith(PORTAL + "/snapshots/")]

    def importCalls(self):
        return [call for call in self.calls if "/configureWithUrl" in call[1]]


class FakeTokenProvider:
    def getAccessToken(self):
        return "token-simulado"

    def withScopes(self, *scopes):
        return self


def buildConfig(tempDir: Path) -> Path:
    data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    data["auth"]["clientId"] = "cccccccc-3333-4333-8333-333333333333"
    data["api"].update(host="127.0.0.1", publicBaseUrl="http://127.0.0.1:8443", sslCertFile="", sslKeyFile="")
    data["api"]["authentication"]["mode"] = "none"
    data["api"]["allowedCallbackHosts"] = []
    data["jobs"].update(databasePath=str(tempDir / "jobs.db"),
                        lockFile=str(tempDir / "api.lock"))
    data["policy"].update(publicLinksEnabled=True, allowedReportNames=[ALLOWED_REPORT, "Sin Publicar"])
    data["portalRecipe"]["enabled"] = True
    path = tempDir / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.cloud = SimulatedMicrosoftCloud()
        self.tempDir = Path(tempfile.mkdtemp())
        container = self.container = Container(loadSettings(buildConfig(self.tempDir)))
        container.delegatedProvider = lambda scope=None: FakeTokenProvider()
        container.reportPublisher().pollIntervalSeconds = 0
        self.patch = mock.patch.object(requests.Session, "request", new=self.cloud.handle)
        self.patch.start()
        self.client = TestClient(container.app())
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.patch.stop()

    # ---------------------------------------------------------------- utilidades
    def publish(self, listItemId):
        response = self.client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": listItemId},
                                                                   "changeSummary": "Prueba integral"})
        self.assertEqual(response.status_code, 202, response.text)
        operation = response.headers["Location"].removeprefix("http://127.0.0.1:8443")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = self.client.get(operation)
            if result.status_code == 200:
                return result.json()
            time.sleep(0.05)
        self.fail("La publicación no terminó a tiempo.")

    def link(self, listItemId):
        return self.client.post("/api/v1/public-links", json={"file": {"listItemId": listItemId}})

    def fileFields(self, listItemId):
        return self.cloud.files[listItemId][1]

    # ----------------------------------------------------------------- escenarios
    def test01PublishOnlyReachesTheWorkspace(self):
        job = self.publish(6)
        self.assertEqual(job["status"], "Succeeded", job)
        reportId = job["result"]["reportId"]
        self.assertEqual(job["file"]["folder"], "Comercial")
        self.assertIsNone(job["result"]["publicUrl"])
        self.assertEqual(self.cloud.folders, [{"id": "folder-1", "displayName": "Comercial"}])
        self.assertEqual(self.cloud.reports[reportId]["folderId"], "folder-1")
        self.assertEqual(self.cloud.portalCalls(), [], "publicar no debe tocar el portal")
        self.assertEqual(len(self.cloud.importCalls()), 1, "Power BI importa el .pbix desde SharePoint")
        fields = self.fileFields(6)
        self.assertEqual((fields["PublishStatus"], fields["PublishedReportId"], fields["PublicUrl"]),
                         ("Publicado", reportId, ""))
        self.assertEqual(fields["PublishMessage"], "Publicado en el área de trabajo.")
        self.assertEqual([(h["Outcome"], h["AreaFolder"]) for h in self.cloud.historyItems], [("Publicado", "Comercial")])

    def test02PublicLinkCreatedThenReusedThenQueried(self):
        reportId = self.publish(6)["result"]["reportId"]
        first = self.link(6)
        self.assertEqual(first.status_code, 200, first.text)
        created = first.json()
        self.assertEqual((created["reportId"], created["reportName"], created["isNewLink"]),
                         (reportId, ALLOWED_REPORT, True))
        decoded = decodePublicUrl(created["publicUrl"])
        self.assertEqual((decoded["t"], decoded["c"]), (TENANT, 4))
        self.assertEqual(decoded["k"], self.cloud.embedCodes[reportId][0]["objectId"])
        self.assertIn(created["publicUrl"].replace("&", "&amp;"), created["iframeHtml"])
        self.assertEqual([m for m, _ in self.cloud.portalCalls()], ["GET", "POST"])
        body = self.cloud.portalPostBodies[0]
        self.assertEqual((body["snapshotEmbedResource"], body["options"]["name"], body["options"]["embedType"]),
                         ("{}", ALLOWED_REPORT, 1))
        self.assertEqual(body["options"]["version"], PORTAL_BUILD, "versión detectada en app.powerbi.com")
        self.assertEqual([(i["ReportId"], i["PublicUrl"]) for i in self.cloud.linkItems],
                         [(reportId.lower(), created["publicUrl"])])
        fields = self.fileFields(6)
        self.assertEqual((fields["PublicUrl"], fields["PublishMessage"]),
                         (created["publicUrl"], "Enlace público generado."))

        portalCallsBefore = len(self.cloud.portalCalls())
        second = self.link(6).json()
        self.assertEqual((second["isNewLink"], second["publicUrl"], second["replacedUrl"]),
                         (False, created["publicUrl"], None))
        self.assertEqual([m for m, _ in self.cloud.portalCalls()[portalCallsBefore:]], ["GET"],
                         "la reutilización solo confirma (lectura) que el código siga activo")
        self.assertEqual(self.fileFields(6)["PublishMessage"], "Se reutilizó el enlace público existente.")

        query = self.client.get(f"/api/v1/public-links/{reportId}")
        self.assertEqual((query.status_code, query.json()["publicUrl"]), (200, created["publicUrl"]))
        self.assertEqual(self.client.get("/api/v1/public-links/no-existe").status_code, 404)

    @unittest.skip("Versión 2: la importación desde SharePoint crea un informe nuevo en cada publicación; "
                   "hoy el reemplazo con el mismo ID se hace desde la carpeta compartida (tests/test_shared_folder.py).")
    def test03RepublishKeepsReportIdAndLink(self):
        first = self.publish(6)["result"]["reportId"]
        link = self.link(6).json()["publicUrl"]
        again = self.publish(6)
        self.assertEqual(again["result"]["reportId"], first)
        self.assertEqual(again["result"]["publicUrl"], link)
        self.assertEqual(self.fileFields(6)["PublicUrl"], link)
        self.assertEqual(self.fileFields(6)["PublishMessage"],
                         "Publicado en el área de trabajo. El enlace público existente sigue vigente.")
        self.assertEqual(len(self.cloud.portalPostBodies), 1)

    def test04RejectsUnpublishedFileWithoutCallingThePortal(self):
        response = self.link(7)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (422, "PolicyViolation"))
        self.assertIn("Publíquelo primero", response.json()["error"]["message"])
        self.assertEqual(self.cloud.portalCalls(), [])

    def test05RejectsReportOutsideTheAllowList(self):
        self.assertEqual(self.publish(8)["status"], "Succeeded")
        response = self.link(8)
        self.assertEqual(response.status_code, 422)
        self.assertIn("lista blanca", response.json()["error"]["message"])
        self.assertEqual(self.cloud.portalCalls(), [])

    def test06ReportDeletedInPowerBi(self):
        reportId = self.publish(6)["result"]["reportId"]
        del self.cloud.reports[reportId]
        response = self.link(6)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (404, "SourceNotFound"))
        self.assertIn("vuelva a publicar", response.json()["error"]["message"])

    def test07PortalFailureDoesNotRegisterAnything(self):
        self.publish(6)
        self.cloud.portalFailure = 400
        response = self.link(6)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (502, "ExternalService"))
        self.assertEqual(self.cloud.linkItems, [])
        self.assertEqual(self.fileFields(6)["PublicUrl"], "")
        self.assertEqual(self.publish(6)["status"], "Succeeded", "la publicación sigue funcionando")

    def test08ReusesCodeCreatedManuallyInThePortal(self):
        reportId = self.publish(6)["result"]["reportId"]
        self.cloud.embedCodes[reportId] = [{"objectId": "eeeeeeee-5555-4555-8555-555555555555", "disabled": False}]
        response = self.link(6).json()
        self.assertEqual(decodePublicUrl(response["publicUrl"])["k"], "eeeeeeee-5555-4555-8555-555555555555")
        self.assertEqual([m for m, _ in self.cloud.portalCalls()], ["GET"], "no crea un segundo código")
        self.assertEqual(len(self.cloud.linkItems), 1, "queda registrado para las siguientes consultas")

    def test10FilePathReferenceAndSharedAreaFolder(self):
        first = self.publish(6)["result"]["reportId"]
        response = self.client.post("/api/v1/sharepoint-imports",
                                    json={"file": {"filePath": "Comercial/Ventas Diarias.pbix"}})
        self.assertEqual(response.status_code, 202, response.text)
        deadline = time.monotonic() + 10
        operation = response.headers["Location"].removeprefix("http://127.0.0.1:8443")
        while (job := self.client.get(operation)).status_code != 200 and time.monotonic() < deadline:
            time.sleep(0.05)
        second = job.json()["result"]["reportId"]
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.cloud.folders), 1, "la carpeta del área se reutiliza")
        self.assertEqual({self.cloud.reports[first]["folderId"], self.cloud.reports[second]["folderId"]}, {"folder-1"})
        link = self.client.post("/api/v1/public-links", json={"file": {"filePath": f"Comercial/{ALLOWED_REPORT}.pbix"}})
        self.assertEqual((link.status_code, link.json()["reportId"]), (200, first))
        missing = self.client.post("/api/v1/public-links", json={"file": {"filePath": "Comercial/No Existe.pbix"}})
        self.assertEqual((missing.status_code, missing.json()["error"]["code"]), (404, "SourceNotFound"))

    def test11HealthReportsSessions(self):
        body = self.client.get("/api/v1/health").json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual([(s["name"], s["status"]) for s in body["sessions"]], [("principal", "ok")])

    def test12LinkDeletedInPowerBiIsReplacedAutomatically(self):
        reportId = self.publish(6)["result"]["reportId"]
        first = self.link(6).json()
        self.cloud.embedCodes[reportId] = []  # alguien elimina el código en ⚙ → Administrar códigos para insertar

        consulted = self.client.get(f"/api/v1/public-links/{reportId}")
        self.assertEqual((consulted.status_code, consulted.json()["error"]["code"]), (404, "PublicLinkNotFound"))
        self.assertIn("ya no existe en Power BI", consulted.json()["error"]["message"])

        renewed = self.link(6).json()
        self.assertEqual((renewed["isNewLink"], renewed["replacedUrl"]), (True, first["publicUrl"]))
        self.assertNotEqual(renewed["publicUrl"], first["publicUrl"])
        self.assertEqual(decodePublicUrl(renewed["publicUrl"])["k"], self.cloud.embedCodes[reportId][0]["objectId"])
        self.assertEqual([i["PublicUrl"] for i in self.cloud.linkItems], [renewed["publicUrl"]], "se reemplaza la fila")
        fields = self.fileFields(6)
        self.assertEqual((fields["PublicUrl"], fields["PublishMessage"]),
                         (renewed["publicUrl"], "El enlace anterior ya no existía en Power BI; se generó uno nuevo."))
        self.assertEqual(self.client.get(f"/api/v1/public-links/{reportId}").json()["publicUrl"], renewed["publicUrl"])
        self.assertEqual(self.link(6).json()["isNewLink"], False, "el nuevo enlace se reutiliza normalmente")

    def test13DisabledCodeIsAlsoReplaced(self):
        reportId = self.publish(6)["result"]["reportId"]
        first = self.link(6).json()
        self.cloud.embedCodes[reportId][0]["disabled"] = True
        renewed = self.link(6).json()
        self.assertEqual((renewed["isNewLink"], renewed["replacedUrl"]), (True, first["publicUrl"]))

    def test14DeletedLinkOutsideTheAllowListIsNotRecreated(self):
        reportId = self.publish(6)["result"]["reportId"]
        self.link(6)
        self.cloud.embedCodes[reportId] = []
        policy = self.container.policy()
        policy.allowedReportNames = set()
        response = self.link(6)
        self.assertEqual(response.status_code, 422)
        self.assertIn("ya no existe en Power BI", response.json()["error"]["message"])
        self.assertEqual(len(self.cloud.portalPostBodies), 1, "no se crea un código nuevo")

    def test09ConcurrentLinkRequestsCreateOneCode(self):
        self.publish(6)
        responses = []
        threads = [threading.Thread(target=lambda: responses.append(self.link(6))) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertTrue(all(r.status_code == 200 for r in responses))
        self.assertEqual(sum(r.json()["isNewLink"] for r in responses), 1)
        self.assertEqual(len(self.cloud.portalPostBodies), 1)
        self.assertEqual(len(self.cloud.linkItems), 1)


if __name__ == "__main__":
    unittest.main()
