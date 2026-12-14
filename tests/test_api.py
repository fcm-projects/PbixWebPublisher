import json
import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from fakes import WORKSPACE, makeSource, waitUntil
from test_jobs import buildSystem
from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import ApiKeyAuthenticator, EntraTokenAuthenticator
from pbixpublisher.infrastructure.notifications.callback_notifier import isAllowedCallback

TENANT = "33333333-4444-5555-6666-777777777777"
AUDIENCE = "api://pbixwebpublisher"


def buildClient(authenticator=None, files=None, delay=0.05):
    files = files or {7: makeSource("item-7", "Ventas.pbix"), 8: makeSource("item-8", "Notas.xlsx")}
    submit, store, dispatcher, publisher, _ = buildSystem(files, delay=delay)
    services = ApiServices(submit, store, dispatcher, authenticator or ApiKeyAuthenticator(["clave-1", "clave-2"]),
                           "1.0.0", publicBaseUrl="https://pbixpublisher.contoso.local:8443", retryAfterSeconds=1)
    return TestClient(createApp(services)), store, dispatcher


HEADERS = {"X-Api-Key": "clave-2"}
BODY = {"file": {"listItemId": 7}, "changeSummary": "Nueva medida"}


class PublicationEndpointTests(unittest.TestCase):
    def testAsyncPatternFromSubmitToResult(self):
        client, store, dispatcher = buildClient()
        response = client.post("/api/v1/sharepoint-imports", json=BODY, headers=HEADERS)
        self.assertEqual(response.status_code, 202)
        job = response.json()
        self.assertEqual(response.headers["Location"],
                         f"https://pbixpublisher.contoso.local:8443/api/v1/publications/{job['jobId']}/operation")
        self.assertEqual(response.headers["Retry-After"], "1")
        self.assertEqual((job["status"], job["workspaceId"], job["requestedBy"]), ("Queued", WORKSPACE, "api-key-2"))

        operationPath = f"/api/v1/publications/{job['jobId']}/operation"
        self.assertTrue(waitUntil(lambda: client.get(operationPath, headers=HEADERS).status_code == 200))
        final = client.get(operationPath, headers=HEADERS).json()
        self.assertEqual(final["status"], "Succeeded")
        self.assertTrue(final["isFinal"])
        self.assertEqual(final["result"]["reportId"], "rep-Ventas")
        self.assertIsNone(final["result"]["publicUrl"])  # publicar no genera enlaces
        self.assertNotIn("makePublic", final)

        status = client.get(f"/api/v1/publications/{job['jobId']}", headers=HEADERS)
        self.assertEqual(status.status_code, 200)
        listing = client.get("/api/v1/publications?status=Succeeded", headers=HEADERS).json()
        self.assertEqual(listing["count"], 1)
        dispatcher.shutdown()

    def testMakePublicTrueIsRejectedWithGuidance(self):
        client, store, dispatcher = buildClient()
        response = client.post("/api/v1/sharepoint-imports", json={**BODY, "makePublic": True}, headers=HEADERS)
        self.assertEqual(response.status_code, 400)
        error = response.json()["error"]
        self.assertEqual(error["code"], "InvalidRequest")
        self.assertIn("/api/v1/public-links", error["message"])
        self.assertEqual(client.get("/api/v1/publications", headers=HEADERS).json()["count"], 0, "no crea trabajo")
        for harmless in (False, None):  # equivalen a solo publicar: se aceptan
            accepted = client.post("/api/v1/sharepoint-imports", json={**BODY, "makePublic": harmless}, headers=HEADERS)
            self.assertEqual(accepted.status_code, 202, harmless)
        self.assertNotIn("makePublic", json.dumps(client.get("/openapi.json").json()), "no se documenta")
        dispatcher.shutdown()

    def testOperationReturns202WhileRunning(self):
        client, store, dispatcher = buildClient(delay=0.5)
        job = client.post("/api/v1/sharepoint-imports", json=BODY, headers=HEADERS).json()
        running = client.get(f"/api/v1/publications/{job['jobId']}/operation", headers=HEADERS)
        self.assertEqual(running.status_code, 202)
        self.assertIn("Location", running.headers)
        duplicate = client.post("/api/v1/sharepoint-imports", json=BODY, headers=HEADERS).json()
        self.assertTrue(duplicate["isDuplicate"])
        self.assertEqual(duplicate["jobId"], job["jobId"])
        dispatcher.shutdown()

    def testErrorMapping(self):
        client, store, dispatcher = buildClient()
        self.assertEqual(client.post("/api/v1/sharepoint-imports", json={"file": {}}, headers=HEADERS).status_code, 400)
        notFound = client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 999}}, headers=HEADERS)
        self.assertEqual((notFound.status_code, notFound.json()["error"]["code"]), (404, "SourceNotFound"))
        notPbix = client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 8}}, headers=HEADERS)
        self.assertEqual((notPbix.status_code, notPbix.json()["error"]["code"]), (422, "PolicyViolation"))
        badWorkspace = client.post("/api/v1/sharepoint-imports", json={**BODY, "workspaceId": "Comercial"}, headers=HEADERS)
        self.assertEqual(badWorkspace.status_code, 422)
        self.assertEqual(client.post("/api/v1/sharepoint-imports", json={"changeSummary": "sin archivo"}, headers=HEADERS).status_code, 422)
        self.assertEqual(client.get("/api/v1/publications/no-existe", headers=HEADERS).status_code, 404)
        dispatcher.shutdown()

    def testApiKeyRequiredButHealthIsPublic(self):
        client, store, dispatcher = buildClient()
        self.assertEqual(client.post("/api/v1/sharepoint-imports", json=BODY).status_code, 401)
        self.assertEqual(client.post("/api/v1/sharepoint-imports", json=BODY, headers={"X-Api-Key": "mala"}).status_code, 401)
        health = client.get("/api/v1/health")
        self.assertEqual((health.status_code, health.json()["version"]), (200, "1.0.0"))
        self.assertEqual(client.get("/openapi.json").json()["info"]["title"], "PbixWebPublisher API")
        dispatcher.shutdown()


class PublicLinkEndpointTests(unittest.TestCase):
    def buildLinkClient(self, publishedReportId="rep-Ventas", allowed=("Ventas",)):
        from dataclasses import replace
        from fakes import FakeEmbedService, FakeRepository, MemoryRegistry, SlowPublisher
        from pbixpublisher.application.create_public_link import CreatePublicLinkUseCase
        from pbixpublisher.domain.policies import PublicationPolicy
        files = {7: replace(makeSource("item-7", "Ventas.pbix"), publishedReportId=publishedReportId)}
        submit, store, dispatcher, _, _ = buildSystem(files)
        registry = MemoryRegistry()
        useCase = CreatePublicLinkUseCase(FakeRepository(files), SlowPublisher(delay=0), registry,
                                          PublicationPolicy(allowedReportNames=allowed), WORKSPACE, FakeEmbedService())
        services = ApiServices(submit, store, dispatcher, ApiKeyAuthenticator(["clave-1"]), "test",
                               publicLinkUseCase=useCase, embedRegistry=registry)
        return TestClient(createApp(services)), dispatcher

    def testCreateThenReuseThenQuery(self):
        client, dispatcher = self.buildLinkClient()
        headers = {"X-Api-Key": "clave-1"}
        first = client.post("/api/v1/public-links", json={"file": {"listItemId": 7}}, headers=headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual((first.json()["reportId"], first.json()["isNewLink"]), ("rep-Ventas", True))
        self.assertTrue(first.json()["publicUrl"].startswith("https://app.powerbi.com/view"))
        second = client.post("/api/v1/public-links", json={"file": {"listItemId": 7}}, headers=headers).json()
        self.assertFalse(second["isNewLink"])
        query = client.get("/api/v1/public-links/rep-Ventas", headers=headers)
        self.assertEqual((query.status_code, query.json()["publicUrl"]), (200, first.json()["publicUrl"]))
        self.assertEqual(client.get("/api/v1/public-links/otro", headers=headers).status_code, 404)
        self.assertEqual(client.post("/api/v1/public-links", json={"file": {"listItemId": 7}}).status_code, 401)
        dispatcher.shutdown()

    def testRejectsUnpublishedFileAndNotAllowedReport(self):
        headers = {"X-Api-Key": "clave-1"}
        for kwargs, fragment in (({"publishedReportId": None}, "Publíquelo primero"),
                                 ({"allowed": ("Otro",)}, "lista blanca")):
            client, dispatcher = self.buildLinkClient(**kwargs)
            response = client.post("/api/v1/public-links", json={"file": {"listItemId": 7}}, headers=headers)
            self.assertEqual((response.status_code, response.json()["error"]["code"]), (422, "PolicyViolation"))
            self.assertIn(fragment, response.json()["error"]["message"])
            dispatcher.shutdown()


class EntraAuthenticationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.authenticator = EntraTokenAuthenticator(TENANT, [AUDIENCE], "Publications.Submit",
                                                    keyResolver=lambda token: cls.key.public_key())

    def token(self, **overrides):
        claims = {"iss": f"https://sts.windows.net/{TENANT}/", "aud": AUDIENCE, "tid": TENANT,
                  "exp": int(time.time()) + 600, "oid": "user-1", "appid": "client-flow",
                  "preferred_username": "bot@contoso.com", "roles": ["Publications.Submit"], **overrides}
        claims = {key: value for key, value in claims.items() if value is not None}
        return {"Authorization": "Bearer " + jwt.encode(claims, self.key, algorithm="RS256")}

    def testValidTokenWithRoleOrScope(self):
        client, store, dispatcher = buildClient(self.authenticator)
        accepted = client.post("/api/v1/sharepoint-imports", json=BODY, headers=self.token())
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(accepted.json()["requestedBy"], "bot@contoso.com")
        delegated = self.token(roles=None, scp="Publications.Submit User.Read")
        self.assertEqual(client.get("/api/v1/publications", headers=delegated).status_code, 200)
        dispatcher.shutdown()

    def testRejectedTokens(self):
        client, store, dispatcher = buildClient(self.authenticator)
        cases = {
            401: [self.token(aud="api://otra"), self.token(exp=int(time.time()) - 3600),
                  self.token(tid="99999999-0000-0000-0000-000000000000"), {}],
            403: [self.token(roles=["Otro.Permiso"])],
        }
        for expected, headerSets in cases.items():
            for headers in headerSets:
                self.assertEqual(client.get("/api/v1/publications", headers=headers).status_code, expected)
        restricted = EntraTokenAuthenticator(TENANT, [AUDIENCE], "Publications.Submit", ["client-portal"],
                                             keyResolver=lambda token: self.key.public_key())
        client2, _, dispatcher2 = buildClient(restricted)
        self.assertEqual(client2.get("/api/v1/publications", headers=self.token()).status_code, 403)
        dispatcher.shutdown()
        dispatcher2.shutdown()


class CallbackPolicyTests(unittest.TestCase):
    def testOnlyHttpsAllowedHosts(self):
        allowed = ["*.logic.azure.com"]
        self.assertTrue(isAllowedCallback("https://prod-12.westus.logic.azure.com/workflows/x", allowed))
        self.assertFalse(isAllowedCallback("http://prod-12.westus.logic.azure.com/workflows/x", allowed))
        self.assertFalse(isAllowedCallback("https://servidor-interno/admin", allowed))
        self.assertFalse(isAllowedCallback(None, allowed))


if __name__ == "__main__":
    unittest.main()
