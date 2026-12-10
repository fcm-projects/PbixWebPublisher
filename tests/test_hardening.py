"""Endurecimiento tras la revisión del código: secretos en errores y logs, tiempos de la autenticación
Basic y escritura del archivo de usuarios en Windows."""
import base64
import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import AuthenticationFailed, BasicAuthenticator, NoAuthenticator, hashPassword
from pbixpublisher.domain.errors import ExternalServiceError
from pbixpublisher.domain.models import JobStatus
from pbixpublisher.domain.redaction import redactSecrets
from pbixpublisher.infrastructure.auth import basic_user_store
from pbixpublisher.infrastructure.auth.basic_user_store import BasicUserStore
from pbixpublisher.infrastructure.runtime.log_redaction import RedactingFilter

from fakes import makeSource
from test_jobs import buildSystem, request, waitUntil

SAS_ERROR = ("HTTPSConnectionPool(host='wabi.blob.core.windows.net', port=443): Max retries exceeded with url: "
             "/imp/Ventas.pbix?sv=2020-08-04&se=2026-12-07&sp=w&sig=AbC%2Bdef%3D&comp=block (Caused by timeout)")


class RedactionTests(unittest.TestCase):
    def testSecretsAreHidden(self):
        cases = {
            SAS_ERROR: "sig=",
            "GET https://contoso.sharepoint.com/_layouts/15/download.aspx?UniqueId=1&tempauth=v1.abc failed": "tempauth",
            "headers={'Authorization': 'Basic Y29uZWN0b3I6c2VjcmV0bw=='}": "Y29uZWN0b3I6",
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789": "abcdefghij",
            "token eyJhbGciOiJSUzI1NiJ9.eyJhdWQiOiJodHRwcyJ9.c2lnbmF0dXJlMTIzNDU2": "eyJhbGci",
        }
        for text, secret in cases.items():
            redacted = redactSecrets(text)
            self.assertNotIn(secret, redacted, text)
            self.assertIn("[oculto]", redacted)

    def testOrdinaryTextIsUntouched(self):
        for text in ("Faltan las credenciales Basic (encabezado Authorization). Modo Basic con contraseña.",
                     "GET https://api.powerbi.com/v1.0/myorg/groups/1/reports?$top=100 -> HTTP 404",
                     "POST /api/v1/publications?status=Failed", "", None):
            self.assertEqual(redactSecrets(text), text)


class ErrorAndLogTests(unittest.TestCase):
    def testFailedJobsStoreTheMessageWithoutTheSignature(self):
        submit, store, dispatcher, publisher, _ = buildSystem({1: makeSource()})
        self.addCleanup(dispatcher.shutdown)
        publisher.publish = mock.Mock(side_effect=ConnectionError(SAS_ERROR))
        job = submit.execute(request(1)).job
        self.assertTrue(waitUntil(lambda: store.get(job.jobId).status.isFinal))
        stored = store.get(job.jobId)
        self.assertEqual(stored.status, JobStatus.FAILED)
        self.assertIn("wabi.blob.core.windows.net", stored.errorMessage)
        self.assertNotIn("sig=", stored.errorMessage)

    def testApiErrorsDoNotReturnTheSignature(self):
        submit, store, dispatcher, *_ = buildSystem({1: makeSource()})
        self.addCleanup(dispatcher.shutdown)
        failing = mock.Mock()
        failing.execute.side_effect = ExternalServiceError(SAS_ERROR)
        client = TestClient(createApp(ApiServices(failing, store, dispatcher, NoAuthenticator(), "1.0.0")))
        with self.assertLogs("pbixpublisher.api", "ERROR"):
            response = client.post("/api/v1/publications", json={"file": {"listItemId": 1}})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("sig=", response.text)

    def testLogMessagesAndTracebacksAreRedacted(self):
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        handler.addFilter(RedactingFilter())
        logger = logging.getLogger("test.redaction")
        logger.addHandler(handler)
        logger.propagate = False
        self.addCleanup(logger.removeHandler, handler)
        logger.warning("Descarga fallida: %s", "https://x.sharepoint.com/download.aspx?tempauth=v1.abc")
        try:
            raise ConnectionError(SAS_ERROR)
        except ConnectionError:
            logger.exception("Trabajo falló")
        text = output.getvalue()
        self.assertNotIn("tempauth=", text)
        self.assertNotIn("sig=", text)
        self.assertIn("Traceback", text)
        self.assertIn("wabi.blob.core.windows.net", text)


class BasicTimingTests(unittest.TestCase):
    def testUnknownUsersCostTheSameAsAWrongPassword(self):
        authenticator = BasicAuthenticator({"conector": hashPassword("Contraseña-de-prueba-2026", iterations=1000)})
        header = {"authorization": "Basic " + base64.b64encode(b"intruso:cualquier-clave").decode()}
        with mock.patch("pbixpublisher.api.security.verifyPassword", return_value=False) as verify:
            with self.assertRaises(AuthenticationFailed):
                authenticator.authenticate(header)
        self.assertEqual(verify.call_count, 1, "también se calcula un hash para usuarios inexistentes")
        self.assertTrue(verify.call_args.args[1].startswith("pbkdf2_sha256$1000$"), "mismas iteraciones que los reales")


class UserFileOnWindowsTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(basic_user_store, "hashPassword", lambda password: hashPassword(password, iterations=1000))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = BasicUserStore(Path(tempfile.mkdtemp()) / ".secrets" / "basic_users.json")

    def testRetriesWhenTheApiIsReadingTheFile(self):
        realReplace = basic_user_store.os.replace
        attempts = []

        def busyTwice(source, target):
            attempts.append(1)
            if len(attempts) <= 2:
                raise PermissionError(13, "El proceso no tiene acceso al archivo")
            realReplace(source, target)

        with mock.patch.object(basic_user_store.os, "replace", busyTwice), mock.patch.object(basic_user_store.time, "sleep"):
            self.assertTrue(self.store.setUser("conector", "Contraseña-de-prueba-2026"))
        self.assertEqual(len(attempts), 3)
        self.assertIn("conector", self.store.hashes())

    def testGivesUpWithAClearErrorIfTheFileStaysLocked(self):
        with mock.patch.object(basic_user_store.os, "replace", side_effect=PermissionError(13, "Bloqueado")), \
                mock.patch.object(basic_user_store.time, "sleep"):
            with self.assertRaises(PermissionError):
                self.store.setUser("conector", "Contraseña-de-prueba-2026")


class JsonEmbedRegistryTests(unittest.TestCase):
    """Registro local de enlaces: se usa cuando no se configura sharepoint.embedRegistryListName."""

    def testSaveFindAndReplace(self):
        from datetime import datetime, timezone

        from pbixpublisher.domain.models import PublicEmbedLink, PublishedReport
        from pbixpublisher.infrastructure.storage.json_embed_registry import JsonFileEmbedRegistry

        registry = JsonFileEmbedRegistry(Path(tempfile.mkdtemp()) / "data" / "registry.json")
        report = PublishedReport("ws-1", "REP-ABC", "ds-1", "Ventas")
        self.assertIsNone(registry.findByReportId("rep-abc"))
        first = PublicEmbedLink("REP-ABC", "https://app.powerbi.com/view?r=uno", "<iframe/>",
                                datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc))
        registry.save(report, first)
        self.assertEqual(registry.findByReportId("rep-abc"), first, "sin distinguir mayúsculas")
        second = PublicEmbedLink("REP-ABC", "https://app.powerbi.com/view?r=dos", "<iframe/>",
                                 datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc))
        registry.save(report, second)
        self.assertEqual(JsonFileEmbedRegistry(registry.path).findByReportId("REP-ABC").url, second.url, "reemplaza")
        self.assertFalse(registry.path.with_suffix(".tmp").exists())


if __name__ == "__main__":
    unittest.main()
