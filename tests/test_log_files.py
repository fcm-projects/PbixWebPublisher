"""Log del servicio en archivo con rotación y comando check-config (despliegue como tarea programada)."""
import contextlib
import io
import json
import logging
import tempfile
import unittest
from logging.handlers import RotatingFileHandler
from pathlib import Path
from unittest import mock

from pbixpublisher.config import LoggingSettings, loadSettings, parseLoggingSettings
from pbixpublisher.infrastructure.runtime.log_files import attachLogFile, configureConsoleLogging
from pbixpublisher.main import main

ROOT = Path(__file__).resolve().parents[1]


def removeFileHandlers():
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, RotatingFileHandler):
            root.removeHandler(handler)
            handler.close()


class LoggingSettingsTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.resolve = lambda value: self.base / value

    def testDefaultsWriteToLogsFolderNextToTheConfig(self):
        settings = parseLoggingSettings(None, self.resolve)
        self.assertEqual(settings, LoggingSettings(self.base / "logs" / "api.log", 10, 10, "INFO"))
        self.assertIsNone(parseLoggingSettings({"file": ""}, self.resolve).file, "cadena vacía = solo consola")
        self.assertEqual(parseLoggingSettings({"level": "warning"}, self.resolve).level, "WARNING")

    def testInvalidValuesAreRejected(self):
        for invalid in ({"archivo": "x"}, {"maxMb": 0}, {"maxMb": 2000}, {"backupCount": 0},
                        {"backupCount": "muchos"}, {"level": "TRACE"}):
            with self.assertRaises(ValueError, msg=invalid):
                parseLoggingSettings(invalid, self.resolve)

    def testExampleConfigHasTheSection(self):
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(data["logging"]["file"], "logs/api.log")


class LogFileTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(removeFileHandlers)
        self.path = Path(tempfile.mkdtemp()) / "logs" / "api.log"
        self.logger = logging.getLogger("pbixpublisher.test.logfile")
        self.logger.setLevel(logging.INFO)

    def testWritesRedactedLinesAndIsIdempotent(self):
        settings = LoggingSettings(self.path, 1, 2, "INFO")
        self.assertEqual(attachLogFile(settings), self.path.resolve())
        attachLogFile(settings)
        handlers = [h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler)]
        self.assertEqual(len(handlers), 1)
        self.logger.info("Descarga: https://x.sharepoint.com/download.aspx?tempauth=v1.secreto")
        handlers[0].flush()
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("pbixpublisher.test.logfile - Descarga: https://x.sharepoint.com/download.aspx?[oculto]", text)
        self.assertNotIn("secreto", text)

    def testRotatesBySizeAndKeepsTheConfiguredCopies(self):
        attachLogFile(LoggingSettings(self.path, 1, 2, "INFO"))
        line = "x" * 1000
        for _ in range(3500):   # ~3.5 MB con archivos de 1 MB
            self.logger.info(line)
        files = sorted(p.name for p in self.path.parent.iterdir())
        self.assertEqual(files, ["api.log", "api.log.1", "api.log.2"])
        self.assertLessEqual(self.path.with_name("api.log.1").stat().st_size, 1024 * 1024)

    def testDisabledFileMeansConsoleOnly(self):
        self.assertIsNone(attachLogFile(LoggingSettings(None)))

    def testWithoutAConsoleNoStreamHandlerIsAdded(self):
        with mock.patch("sys.stderr", None):
            configureConsoleLogging(logging.INFO)
        self.assertFalse(any(type(h) is logging.StreamHandler for h in logging.getLogger().handlers))
        configureConsoleLogging(logging.INFO)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(removeFileHandlers)
        self.dir = Path(tempfile.mkdtemp())
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["auth"]["clientId"] = "cccccccc-3333-4333-8333-333333333333"
        data["jobs"].update(databasePath=str(self.dir / "jobs.db"), workDir=str(self.dir / "work"),
                            lockFile=str(self.dir / "api.lock"))
        self.configPath = self.dir / "config.json"
        self.configPath.write_text(json.dumps(data), encoding="utf-8")

    def testServeWritesToTheFileAndSendsUvicornLogsThere(self):
        data = json.loads(self.configPath.read_text(encoding="utf-8"))
        data["api"]["authentication"]["mode"] = "none"
        self.configPath.write_text(json.dumps(data), encoding="utf-8")
        # Sin red: el cliente de MSAL consultaría al inquilino de Entra ID al crearse.
        with mock.patch("uvicorn.run") as run, mock.patch("msal.PublicClientApplication"):
            self.assertEqual(main(["--config", str(self.configPath), "serve"]), 0)
        self.assertIsNone(run.call_args.kwargs["log_config"])
        logFile = self.dir / "logs" / "api.log"
        for handler in logging.getLogger().handlers:
            handler.flush()
        self.assertIn("Log en", logFile.read_text(encoding="utf-8"))

    def testCheckConfigSummarizesWithoutSecrets(self):
        output = io.StringIO()
        with mock.patch("pbixpublisher.infrastructure.auth.basic_user_store.BasicUserStore.hashes",
                        return_value={"conector": "pbkdf2_sha256$1000$c2Fs$aGFzaA=="}), \
                contextlib.redirect_stdout(output):
            self.assertEqual(main(["--config", str(self.configPath), "check-config"]), 0)
        summary = json.loads(output.getvalue())
        self.assertTrue(summary["valid"])
        self.assertEqual((summary["api"]["authentication"], summary["api"]["basicUsers"]), ("basic", 1))
        self.assertEqual(summary["logging"]["file"], str(self.dir / "logs" / "api.log"))
        self.assertEqual(summary["sessionFiles"], {"principal": False})
        self.assertNotIn("pbkdf2", output.getvalue())

    def testInvalidLoggingStopsWithAClearMessage(self):
        data = json.loads(self.configPath.read_text(encoding="utf-8"))
        data["logging"]["maxMb"] = 0
        self.configPath.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError) as context:
            loadSettings(self.configPath)
        self.assertIn("logging.maxMb", str(context.exception))


if __name__ == "__main__":
    unittest.main()
