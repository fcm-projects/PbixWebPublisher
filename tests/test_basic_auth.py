"""Autenticación Basic para el conector que llega por la puerta de enlace de datos local."""
import base64
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import (
    AuthenticationFailed, BasicAuthenticator, hashPassword, parseBasicUsers, verifyPassword)
from pbixpublisher.config import loadSettings
from pbixpublisher.domain.errors import PublisherError
from pbixpublisher.infrastructure.auth.basic_user_store import BasicUserStore, ReloadingUserProvider
from pbixpublisher.main import Container, main

from fakes import makeSource
from test_jobs import buildSystem

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Contraseña-de-prueba-2026"
FAST_HASH = hashPassword(PASSWORD, iterations=1000)  # rápido para las pruebas; el comando usa 600 000


def basic(user, password):
    return {"authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


class PasswordHashTests(unittest.TestCase):
    def testHashIsSaltedAndVerifiable(self):
        first, second = hashPassword(PASSWORD, iterations=1000), hashPassword(PASSWORD, iterations=1000)
        self.assertNotEqual(first, second, "cada hash lleva su propia sal")
        self.assertTrue(first.startswith("pbkdf2_sha256$1000$"))
        self.assertNotIn(PASSWORD, first)
        self.assertTrue(verifyPassword(PASSWORD, first))
        self.assertFalse(verifyPassword("otra", first))
        self.assertFalse(verifyPassword(PASSWORD, "md5$1$x$y"))
        self.assertFalse(verifyPassword(PASSWORD, "basura"))
        self.assertTrue(hashPassword(PASSWORD).startswith("pbkdf2_sha256$600000$"))

    def testParsesSeveralUsersForRotation(self):
        users = parseBasicUsers(f"conector:{FAST_HASH}; conector2:{FAST_HASH}")
        self.assertEqual(sorted(users), ["conector", "conector2"])
        for invalid in ("conector", f"conector:{PASSWORD}", f":{FAST_HASH}"):
            with self.assertRaises(ValueError):
                parseBasicUsers(invalid)


class BasicAuthenticatorTests(unittest.TestCase):
    def testValidAndInvalidCredentials(self):
        authenticator = BasicAuthenticator({"conector": FAST_HASH})
        principal = authenticator.authenticate(basic("conector", PASSWORD))
        self.assertEqual((principal.name, principal.method), ("conector", "basic"))
        for headers in (basic("conector", "mala"), basic("otro", PASSWORD), {}, {"authorization": "Bearer x"},
                        {"authorization": "Basic %%%"}, {"authorization": "Basic " + base64.b64encode(b"sinpuntos").decode()}):
            with self.assertRaises(AuthenticationFailed) as context:
                authenticator.authenticate(headers)
            self.assertEqual((context.exception.statusCode, context.exception.challenge), (401, "Basic"))

    def testRemembersValidCredentialsForAWhile(self):
        now = [0.0]
        authenticator = BasicAuthenticator({"conector": FAST_HASH}, cacheSeconds=600, clock=lambda: now[0])
        with mock.patch("pbixpublisher.api.security.verifyPassword", wraps=verifyPassword) as verify:
            authenticator.authenticate(basic("conector", PASSWORD))
            authenticator.authenticate(basic("conector", PASSWORD))
            self.assertEqual(verify.call_count, 1)
            now[0] = 601
            authenticator.authenticate(basic("conector", PASSWORD))
            self.assertEqual(verify.call_count, 2)
            with self.assertRaises(AuthenticationFailed):
                authenticator.authenticate(basic("conector", "mala"))  # una contraseña errónea nunca usa el caché

    def testApiAnswers401WithBasicChallenge(self):
        submit, store, dispatcher, _, _ = buildSystem({7: makeSource("item-7", "Ventas.pbix")})
        self.addCleanup(dispatcher.shutdown)
        client = TestClient(createApp(ApiServices(submit, store, dispatcher, BasicAuthenticator({"conector": FAST_HASH}), "1.0.0")))
        denied = client.get("/api/v1/publications", headers=basic("conector", "mala"))
        self.assertEqual(denied.status_code, 401)
        self.assertEqual(denied.headers["WWW-Authenticate"], 'Basic realm="PbixWebPublisher"')
        accepted = client.post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 7}}, headers=basic("conector", PASSWORD))
        self.assertEqual((accepted.status_code, accepted.json()["requestedBy"]), (202, "conector"))


class BasicConfigurationTests(unittest.TestCase):
    def configPath(self):
        tempDir = Path(tempfile.mkdtemp())
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["auth"]["clientId"] = "cccccccc-3333-4333-8333-333333333333"
        path = tempDir / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def testExampleUsesBasicAndRequiresAtLeastOneUser(self):
        path = self.configPath()
        with mock.patch.dict(os.environ, {"PBIX_PUBLISHER_BASIC_USERS": ""}):
            settings = loadSettings(path)
            self.assertEqual(settings.api.authentication.mode, "basic")
            self.assertEqual(settings.api.authentication.basicUsersFile, path.parent / ".secrets" / "basic_users.json")
            with self.assertRaises(PublisherError) as context:
                Container(settings).authenticator()
        self.assertIn("user set --user conector-powerautomate --generate", str(context.exception))
        with mock.patch.dict(os.environ, {"PBIX_PUBLISHER_BASIC_USERS": f"conector:{FAST_HASH}"}):
            authenticator = Container(loadSettings(path)).authenticator()
            self.assertIsInstance(authenticator, BasicAuthenticator)
            self.assertEqual(authenticator.authenticate(basic("conector", PASSWORD)).name, "conector")

    def testConnectorDefinitionUsesBasicThroughTheGateway(self):
        swagger = json.loads((ROOT / "connector/apiDefinition.swagger.json").read_text(encoding="utf-8"))
        self.assertEqual(swagger["securityDefinitions"], {"basic_auth": {"type": "basic"}})
        self.assertEqual((swagger["host"], swagger["schemes"]), ("127.0.0.1:8443", ["http"]))


class FastHashes:
    """El comando y el almacén usan 600 000 iteraciones; en las pruebas se reducen para que sean rápidas."""

    def setUp(self):
        from pbixpublisher.infrastructure.auth import basic_user_store
        patcher = mock.patch.object(basic_user_store, "hashPassword", lambda password: hashPassword(password, iterations=1000))
        patcher.start()
        self.addCleanup(patcher.stop)


class UserStoreTests(FastHashes, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.store = BasicUserStore(Path(tempfile.mkdtemp()) / ".secrets" / "basic_users.json")

    def testSetRotateRemoveAndListWithoutSecrets(self):
        self.assertTrue(self.store.setUser("conector", PASSWORD))
        firstHash = self.store.hashes()["conector"]
        self.assertFalse(self.store.setUser("conector", PASSWORD + "-nueva"), "rotación")
        self.assertNotEqual(self.store.hashes()["conector"], firstHash)
        raw = self.store.path.read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, raw)
        listing = json.dumps(self.store.describe())
        self.assertIn("conector", listing)
        self.assertNotIn("pbkdf2", listing, "el listado no muestra hashes")
        self.assertTrue(self.store.removeUser("conector"))
        self.assertFalse(self.store.removeUser("conector"))
        self.assertEqual(self.store.hashes(), {})
        for invalid in (("con:ector", PASSWORD), ("conector", "corta")):
            with self.assertRaises(ValueError):
                self.store.setUser(*invalid)

    def testChangesApplyWithoutRestartAndRevokeImmediately(self):
        now = [0.0]
        self.store.setUser("conector", PASSWORD)
        provider = ReloadingUserProvider(self.store, checkSeconds=0, clock=lambda: now[0])
        authenticator = BasicAuthenticator(provider)
        self.assertEqual(authenticator.authenticate(basic("conector", PASSWORD)).name, "conector")

        self.store.setUser("conector-2", PASSWORD)          # alta en caliente
        self.assertEqual(authenticator.authenticate(basic("conector-2", PASSWORD)).name, "conector-2")
        self.store.setUser("conector", PASSWORD + "-rotada")  # rotación: la anterior deja de valer aunque estaba en caché
        with self.assertRaises(AuthenticationFailed):
            authenticator.authenticate(basic("conector", PASSWORD))
        self.store.removeUser("conector-2")                  # baja inmediata
        with self.assertRaises(AuthenticationFailed):
            authenticator.authenticate(basic("conector-2", PASSWORD))

    def testRotationWithSameDateAndSizeRevokesTheOldPassword(self):
        # En Windows la rotación puede quedar con la misma fecha del archivo y el hash tiene el mismo largo.
        self.store.setUser("conector", PASSWORD)
        stamp = self.store.path.stat().st_mtime_ns
        provider = ReloadingUserProvider(self.store, checkSeconds=0)
        authenticator = BasicAuthenticator(provider)
        self.assertEqual(authenticator.authenticate(basic("conector", PASSWORD)).name, "conector")
        size = self.store.path.stat().st_size
        self.store.setUser("conector", PASSWORD[::-1])
        os.utime(self.store.path, ns=(stamp, stamp))
        self.assertEqual(self.store.path.stat().st_size, size, "la prueba exige el mismo tamaño")
        with self.assertRaises(AuthenticationFailed):
            authenticator.authenticate(basic("conector", PASSWORD))
        self.assertEqual(authenticator.authenticate(basic("conector", PASSWORD[::-1])).name, "conector")

    def testFileInUseKeepsTheLoadedUsers(self):
        self.store.setUser("conector", PASSWORD)
        provider = ReloadingUserProvider(self.store, checkSeconds=0)
        self.assertIn("conector", provider())
        with mock.patch.object(Path, "read_bytes", side_effect=PermissionError("en uso")):
            self.assertIn("conector", provider())

    def testCorruptFileKeepsTheLastValidUsers(self):
        self.store.setUser("conector", PASSWORD)
        provider = ReloadingUserProvider(self.store, checkSeconds=0)
        self.assertIn("conector", provider())
        self.store.path.write_text("{ archivo dañado", encoding="utf-8")
        with self.assertLogs("pbixpublisher.infrastructure.auth.basic_user_store", "ERROR"):
            self.assertIn("conector", provider())


class UserCommandTests(FastHashes, unittest.TestCase):
    def setUp(self):
        super().setUp()
        tempDir = Path(tempfile.mkdtemp())
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["auth"]["clientId"] = "cccccccc-3333-4333-8333-333333333333"
        self.configPath = tempDir / "config.json"
        self.configPath.write_text(json.dumps(data), encoding="utf-8")
        self.store = BasicUserStore(tempDir / ".secrets" / "basic_users.json")

    def runCli(self, *args, passwords=()):
        output = io.StringIO()
        with mock.patch("getpass.getpass", side_effect=list(passwords)), contextlib.redirect_stdout(output):
            exitCode = main(["--config", str(self.configPath), "user", *args])
        return exitCode, output.getvalue()

    def testGenerateShowsThePasswordOnceAndStoresOnlyTheHash(self):
        exitCode, output = self.runCli("set", "--user", "conector-powerautomate", "--generate")
        self.assertEqual(exitCode, 0)
        password = output.strip().splitlines()[-1]
        self.assertEqual(len(password), 32)
        self.assertNotIn(password, self.store.path.read_text(encoding="utf-8"))
        self.assertTrue(verifyPassword(password, self.store.hashes()["conector-powerautomate"]))

    def testTypedPasswordListAndRemove(self):
        self.assertEqual(self.runCli("set", "--user", "conector", passwords=[PASSWORD, PASSWORD])[0], 0)
        self.assertEqual(self.runCli("set", "--user", "conector", passwords=[PASSWORD, "otra"])[0], 1)
        exitCode, output = self.runCli("list")
        self.assertEqual(exitCode, 0)
        self.assertIn('"user": "conector"', output)
        self.assertNotIn("pbkdf2", output)
        self.assertEqual(self.runCli("remove", "--user", "conector")[0], 0)
        self.assertEqual(self.runCli("remove", "--user", "conector")[0], 1)


class HashPasswordCommandTests(unittest.TestCase):
    def run_command(self, user, passwords):
        output = io.StringIO()
        with mock.patch("getpass.getpass", side_effect=passwords), contextlib.redirect_stdout(output):
            exitCode = main(["hash-password", "--user", user])
        return exitCode, output.getvalue()

    def testPrintsTheLineForTheEnvironmentVariable(self):
        with mock.patch("pbixpublisher.api.security.PASSWORD_HASH_ITERATIONS", 1000):
            exitCode, output = self.run_command("conector", [PASSWORD, PASSWORD])
        self.assertEqual(exitCode, 0)
        line = output.strip().splitlines()[-1]
        user, storedHash = line.split(":", 1)
        self.assertEqual(user, "conector")
        self.assertTrue(verifyPassword(PASSWORD, storedHash))
        self.assertNotIn(PASSWORD, output)

    def testRejectsShortMismatchedOrInvalidInput(self):
        self.assertEqual(self.run_command("conector", ["corta"])[0], 1)
        self.assertEqual(self.run_command("conector", [PASSWORD, PASSWORD + "x"])[0], 1)
        self.assertEqual(self.run_command("con:ector", [PASSWORD, PASSWORD])[0], 1)


if __name__ == "__main__":
    unittest.main()
