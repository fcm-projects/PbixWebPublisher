import base64
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from pbixpublisher.domain.errors import ImportFailedError
from pbixpublisher.domain.models import PbixPackage
from pbixpublisher.infrastructure.powerbi.blob_uploader import BlobBlockUploader
from pbixpublisher.infrastructure.powerbi.import_publisher import PowerBiImportPublisher

WORKSPACE = "11111111-2222-3333-4444-555555555555"


def makePackage(sizeBytes, name="Ventas.pbix"):
    path = Path(tempfile.mkdtemp()) / name
    path.write_bytes(b"A" * sizeBytes)
    return PbixPackage(name, "Ventas", path, str(path))


class FakeResponse:
    def __init__(self, payload=None):
        self.payload = payload or {}

    def json(self):
        return self.payload


class FakePowerBiClient:
    def __init__(self, isOnDedicatedCapacity=True):
        self.calls = []
        self.isOnDedicatedCapacity = isOnDedicatedCapacity
        self.uploadedBodies = []

    def request(self, method, url, params=None, json=None, files=None, headers=None,
                bodyFactory=None, stream=False, timeoutSeconds=None):
        self.calls.append((method, url, params, json))
        if bodyFactory is not None:
            body, bodyHeaders = bodyFactory()
            self.uploadedBodies.append((body.read(), bodyHeaders))
            body.close()
        if url == "/groups":
            return FakeResponse({"value": [{"id": WORKSPACE, "name": "Comercial",
                                            "isOnDedicatedCapacity": self.isOnDedicatedCapacity}]})
        if url.endswith("/createTemporaryUploadLocation"):
            return FakeResponse({"url": "https://blob.example/container/file.pbix?sv=1&sig=secret"})
        if url == f"/groups/{WORKSPACE}/imports" and method == "POST":
            return FakeResponse({"id": "import-1"})
        if url == f"/groups/{WORKSPACE}/imports/import-1":
            return FakeResponse({"importState": "Succeeded", "reports": [{"id": "REP-1", "name": "Ventas"}],
                                 "datasets": [{"id": "DS-1"}]})
        raise AssertionError(f"Llamada inesperada: {method} {url}")


class FakeBlobUploader:
    def __init__(self):
        self.uploads = []

    def upload(self, sasUrl, filePath):
        self.uploads.append((sasUrl, Path(filePath).stat().st_size))
        return 1


class ImportPublisherTests(unittest.TestCase):
    def testSmallFileUsesStreamingMultipart(self):
        client, uploader = FakePowerBiClient(), FakeBlobUploader()
        publisher = PowerBiImportPublisher(client, uploader, pollIntervalSeconds=0, largeFileThresholdBytes=100)
        report = publisher.publish(makePackage(50), WORKSPACE)
        self.assertEqual(report.reportId, "REP-1")
        body, headers = client.uploadedBodies[0]
        self.assertIn(b'filename="Ventas.pbix"', body)
        self.assertIn(b"A" * 50, body)
        self.assertTrue(headers["Content-Type"].startswith("multipart/form-data; boundary="))
        self.assertEqual(client.calls[0][2]["nameConflict"], "CreateOrOverwrite")
        self.assertEqual(uploader.uploads, [])

    def testLargeFileUsesTemporaryUploadLocation(self):
        client, uploader = FakePowerBiClient(), FakeBlobUploader()
        publisher = PowerBiImportPublisher(client, uploader, pollIntervalSeconds=0, largeFileThresholdBytes=100)
        publisher.publish(makePackage(150), WORKSPACE)
        self.assertEqual(uploader.uploads, [("https://blob.example/container/file.pbix?sv=1&sig=secret", 150)])
        importCall = [c for c in client.calls if c[0] == "POST" and c[1] == f"/groups/{WORKSPACE}/imports"][0]
        self.assertEqual(importCall[3], {"fileUrl": "https://blob.example/container/file.pbix?sv=1&sig=secret"})
        self.assertEqual(client.uploadedBodies, [])

    def testFolderIsSentAsSubfolderObjectIdOnBothRoutes(self):
        for size in (50, 150):
            client, uploader = FakePowerBiClient(), FakeBlobUploader()
            publisher = PowerBiImportPublisher(client, uploader, pollIntervalSeconds=0, largeFileThresholdBytes=100)
            report = publisher.publish(makePackage(size), WORKSPACE, folderId="F-123")
            importCall = [c for c in client.calls if c[0] == "POST" and c[1] == f"/groups/{WORKSPACE}/imports"][0]
            self.assertEqual(importCall[2]["subfolderObjectId"], "F-123")
            self.assertEqual(report.folderId, "F-123")
        client = FakePowerBiClient()
        PowerBiImportPublisher(client, FakeBlobUploader(), pollIntervalSeconds=0).publish(makePackage(10), WORKSPACE)
        self.assertNotIn("subfolderObjectId", client.calls[0][2])

    def testLargeFileRejectedOnSharedWorkspace(self):
        client, uploader = FakePowerBiClient(isOnDedicatedCapacity=False), FakeBlobUploader()
        publisher = PowerBiImportPublisher(client, uploader, pollIntervalSeconds=0, largeFileThresholdBytes=100)
        with self.assertRaises(ImportFailedError) as context:
            publisher.publish(makePackage(150), WORKSPACE)
        self.assertIn("Comercial", str(context.exception))
        self.assertEqual(uploader.uploads, [])


class FakeBlobResponse:
    def __init__(self, statusCode=201):
        self.status_code = statusCode
        self.ok = 200 <= statusCode < 300
        self.text = ""
        self.headers = {}


class FakeSession:
    def __init__(self, failFirst=False):
        self.puts = []
        self.failFirst = failFirst

    def put(self, url, data=None, headers=None, timeout=None):
        if self.failFirst:
            self.failFirst = False
            return FakeBlobResponse(503)
        self.puts.append((url, data, headers))
        return FakeBlobResponse(201)


class BlobBlockUploaderTests(unittest.TestCase):
    def testUploadsInBlocksAndCommitsList(self):
        path = Path(tempfile.mkdtemp()) / "big.pbix"
        path.write_bytes(b"0123456789" * 25)  # 250 bytes -> bloques de 100, 100, 50
        session = FakeSession(failFirst=True)
        uploader = BlobBlockUploader(blockSizeBytes=100, session=session)
        with mock.patch("pbixpublisher.infrastructure.powerbi.blob_uploader.time.sleep"):  # sin esperas
            blocks = uploader.upload("https://blob.example/c/f.pbix?sig=x", path)
        self.assertEqual(blocks, 3)
        blockPuts, commit = session.puts[:-1], session.puts[-1]
        self.assertEqual([len(data) for _, data, _ in blockPuts], [100, 100, 50])
        ids = [parse_qs(urlparse(url).query)["blockid"][0] for url, _, _ in blockPuts]
        self.assertEqual([base64.b64decode(i).decode() for i in ids], ["00000000", "00000001", "00000002"])
        self.assertIn("comp=blocklist", commit[0])
        self.assertEqual(commit[1].decode().count("<Latest>"), 3)
        self.assertEqual(commit[2]["x-ms-version"], "2021-08-06")


if __name__ == "__main__":
    unittest.main()
