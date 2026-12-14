"""La definición del conector (connector/apiDefinition.swagger.json) debe describir las respuestas reales de la API.

Reglas como las de la pestaña Test de Power Automate: un valor null exige x-nullable, los enteros y números
llevan format (int32/float), no se usa format date-time y todo campo devuelto debe estar declarado.
"""
import json
import time
import unittest
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from fakes import WORKSPACE, FakeEmbedService, FakeRepository, MemoryRegistry, SlowPublisher, makeSource
from test_jobs import buildSystem
from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import ApiKeyAuthenticator
from pbixpublisher.application.create_public_link import CreatePublicLinkUseCase
from pbixpublisher.domain.policies import PublicationPolicy

SPEC = json.loads((Path(__file__).resolve().parents[1] / "connector" / "apiDefinition.swagger.json").read_text(encoding="utf-8"))
HEADERS = {"X-Api-Key": "clave-1"}
PY_TYPES = {"string": str, "boolean": bool, "object": dict, "array": list}


def resolve(schema):
    while "$ref" in schema:
        schema = SPEC["definitions"][schema["$ref"].split("/")[-1]]
    return schema


def findIssues(value, schema, path, issues):
    schema = resolve(schema)
    if value is None:
        if not schema.get("x-nullable"):
            issues.append(f"{path}: llega null y no es x-nullable")
        return
    kind = schema.get("type")
    if kind == "integer":
        if not isinstance(value, int) or isinstance(value, bool) or schema.get("format") not in ("int32", "int64"):
            issues.append(f"{path}: entero sin format int32/int64 o de otro tipo")
    elif kind == "number":
        if not isinstance(value, (int, float)) or schema.get("format") not in ("float", "double"):
            issues.append(f"{path}: número sin format float/double o de otro tipo")
    elif kind in PY_TYPES and not isinstance(value, PY_TYPES[kind]):
        issues.append(f"{path}: se esperaba {kind}")
    if schema.get("format") == "date-time":
        issues.append(f"{path}: format date-time genera avisos en Power Automate")
    if kind == "object" and isinstance(value, dict):
        props = schema.get("properties", {})
        for key, item in value.items():
            if key not in props:
                issues.append(f"{path}.{key}: campo no declarado")
            else:
                findIssues(item, props[key], f"{path}.{key}", issues)
    if kind == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            findIssues(item, schema.get("items", {}), f"{path}[{index}]", issues)


class ConnectorSchemaTests(unittest.TestCase):
    def setUp(self):
        self.issues = []

    def record(self, method, route, response):
        operation = SPEC["paths"][route][method]
        declared = operation["responses"].get(str(response.status_code))
        label = f"{operation['operationId']} {response.status_code}"
        self.assertIsNotNone(declared, f"{label}: código de respuesta no declarado")
        if response.content:
            self.assertIn("schema", declared, f"{label}: respuesta sin esquema")
            findIssues(response.json(), declared["schema"], label, self.issues)

    def waitFinal(self, client, jobId):
        for _ in range(100):
            job = client.get(f"/api/v1/publications/{jobId}", headers=HEADERS).json()
            if job["isFinal"]:
                return
            time.sleep(0.02)

    def testPublicationResponsesMatchTheDefinition(self):
        files = {7: makeSource("item-7", "Ventas.pbix"), 8: makeSource("item-8", "Notas.xlsx"),
                 9: makeSource("item-9", "Falla.pbix")}
        submit, store, dispatcher, publisher, _ = buildSystem(files, delay=0.01)
        self.addCleanup(dispatcher.shutdown)
        publisher.failFor = {"Falla"}
        client = TestClient(createApp(ApiServices(submit, store, dispatcher, ApiKeyAuthenticator(["clave-1"]), "1.0.0",
                                                  publicBaseUrl="http://servidor:8443", retryAfterSeconds=1)))
        accepted = client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 7}}, headers=HEADERS)
        self.record("post", "/sharepoint-imports", accepted)
        jobId = accepted.json()["jobId"]
        self.record("get", "/publications/{jobId}/operation", client.get(f"/api/v1/publications/{jobId}/operation", headers=HEADERS))
        failed = client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 9}}, headers=HEADERS).json()["jobId"]
        self.waitFinal(client, jobId)
        self.waitFinal(client, failed)
        for job in (jobId, failed):
            self.record("get", "/publications/{jobId}", client.get(f"/api/v1/publications/{job}", headers=HEADERS))
            self.record("get", "/publications/{jobId}/operation", client.get(f"/api/v1/publications/{job}/operation", headers=HEADERS))
        for body in ({"file": {"listItemId": 8}}, {"file": {}}, {"file": {"listItemId": 99}}):
            self.record("post", "/sharepoint-imports", client.post("/api/v1/sharepoint-imports", json=body, headers=HEADERS))
        self.record("get", "/publications", client.get("/api/v1/publications?limit=10", headers=HEADERS))
        self.record("get", "/publications/{jobId}", client.get("/api/v1/publications/no-existe", headers=HEADERS))
        self.record("get", "/health", client.get("/api/v1/health"))
        self.assertEqual(self.issues, [])

    def testSharedFolderResponsesMatchTheDefinition(self):
        from test_shared_folder import buildApi, makeFolder

        client, store, dispatcher, *_ = buildApi(makeFolder())
        self.addCleanup(dispatcher.shutdown)
        accepted = client.post("/api/v1/shared-folder-uploads", json={"filePath": "Comercial/Ventas.pbix"}, headers=HEADERS)
        self.record("post", "/shared-folder-uploads", accepted)
        jobId = accepted.json()["jobId"]
        self.waitFinal(client, jobId)
        self.record("get", "/publications/{jobId}", client.get(f"/api/v1/publications/{jobId}", headers=HEADERS))
        for body in ({"filePath": "../x.pbix"}, {"filePath": "Comercial/NoExiste.pbix"}):
            self.record("post", "/shared-folder-uploads", client.post("/api/v1/shared-folder-uploads", json=body, headers=HEADERS))
        reportId = store.get(jobId).reportId
        self.record("post", "/public-links/{reportId}", client.post(f"/api/v1/public-links/{reportId}", headers=HEADERS))
        self.assertEqual(self.issues, [])

    def testPublicLinkResponsesMatchTheDefinition(self):
        files = {7: replace(makeSource("item-7", "Ventas.pbix"), publishedReportId="rep-Ventas")}
        submit, store, dispatcher, _, _ = buildSystem(files)
        self.addCleanup(dispatcher.shutdown)
        registry = MemoryRegistry()
        useCase = CreatePublicLinkUseCase(FakeRepository(files), SlowPublisher(delay=0), registry,
                                          PublicationPolicy(allowedReportNames=("Ventas",)), WORKSPACE, FakeEmbedService())
        client = TestClient(createApp(ApiServices(submit, store, dispatcher, ApiKeyAuthenticator(["clave-1"]), "1.0.0",
                                                  publicLinkUseCase=useCase, embedRegistry=registry)))
        for _ in range(2):
            self.record("post", "/public-links", client.post("/api/v1/public-links", json={"file": {"listItemId": 7}}, headers=HEADERS))
        self.record("get", "/public-links/{reportId}", client.get("/api/v1/public-links/rep-Ventas", headers=HEADERS))
        self.record("get", "/public-links/{reportId}", client.get("/api/v1/public-links/otro", headers=HEADERS))
        self.assertEqual(self.issues, [])


if __name__ == "__main__":
    unittest.main()
