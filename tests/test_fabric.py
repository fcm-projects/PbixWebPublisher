import json
import tempfile
import threading
import unittest
from pathlib import Path

from pbixpublisher.config import loadSettings
from pbixpublisher.infrastructure.fabric.folder_service import FabricWorkspaceFolderService
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError

WORKSPACE = "11111111-2222-3333-4444-555555555555"


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class FakeFabricClient:
    """Simula Folders y Items de Fabric, con paginación por continuationToken."""

    def __init__(self, folders=None, items=None, conflictOnCreate=False):
        self.folders = list(folders or [])
        self.items = list(items or [])
        self.conflictOnCreate = conflictOnCreate
        self.calls = []
        self.lock = threading.Lock()

    def request(self, method, url, params=None, json=None, **kwargs):
        with self.lock:
            self.calls.append((method, url, params, json))
            if url == f"/workspaces/{WORKSPACE}/folders" and method == "GET":
                return FakeResponse({"value": self.folders})
            if url == f"/workspaces/{WORKSPACE}/folders" and method == "POST":
                if self.conflictOnCreate:
                    self.folders.append({"id": "F-OTRO", "displayName": json["displayName"]})
                    raise ExternalApiError("POST", url, 409, '{"errorCode":"FolderDisplayNameAlreadyInUse"}', "r")
                folder = {"id": f"F-{len(self.folders) + 1}", "displayName": json["displayName"]}
                self.folders.append(folder)
                return FakeResponse(folder)
            if url == f"/workspaces/{WORKSPACE}/items":
                matching = [item for item in self.items if item["type"] == params["type"]]
                if params.get("continuationToken") == "page-2":
                    return FakeResponse({"value": matching[1:]})
                if len(matching) > 1:
                    return FakeResponse({"value": matching[:1], "continuationToken": "page-2"})
                return FakeResponse({"value": matching})
            raise AssertionError(f"Llamada inesperada: {method} {url}")


class FolderServiceTests(unittest.TestCase):
    def testFindsTopLevelFolderIgnoringCase(self):
        client = FakeFabricClient(folders=[{"id": "F-SUB", "displayName": "Comercial", "parentFolderId": "F-X"},
                                           {"id": "F-1", "displayName": "COMERCIAL"}])
        service = FabricWorkspaceFolderService(client)
        self.assertEqual(service.findFolderId(WORKSPACE, "Comercial"), "F-1")
        self.assertIsNone(service.findFolderId(WORKSPACE, "Finanzas"))
        self.assertEqual(client.calls[0][2], {"recursive": "false"})

    def testCreateFolderOnlyOnceEvenInParallel(self):
        client = FakeFabricClient()
        service = FabricWorkspaceFolderService(client)
        results = []
        threads = [threading.Thread(target=lambda: results.append(service.createFolder(WORKSPACE, "Comercial")))
                   for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(set(results), {"F-1"})
        self.assertEqual(sum(1 for call in client.calls if call[0] == "POST"), 1)

    def testCreateFolderRecoversFromNameConflict(self):
        client = FakeFabricClient(conflictOnCreate=True)
        self.assertEqual(FabricWorkspaceFolderService(client).createFolder(WORKSPACE, "Comercial"), "F-OTRO")

    def testFindItemFoldersAcrossTypesAndPages(self):
        client = FakeFabricClient(items=[
            {"type": "Report", "displayName": "Otro", "folderId": "F-9"},
            {"type": "Report", "displayName": "Ventas", "folderId": "F-1"},
            {"type": "SemanticModel", "displayName": "ventas"},
        ])
        folders = FabricWorkspaceFolderService(client).findItemFolders(WORKSPACE, "Ventas")
        self.assertEqual(folders, ["F-1", None])

    def testFindReportIdsOnlyListsReportsWithThatName(self):
        client = FakeFabricClient(items=[
            {"type": "Report", "id": "R-9", "displayName": "Otro"},
            {"type": "Report", "id": "R-1", "displayName": "Ventas "},
            {"type": "SemanticModel", "id": "M-1", "displayName": "Ventas"},
        ])
        self.assertEqual(FabricWorkspaceFolderService(client).findReportIds(WORKSPACE, "ventas"), ["R-1"])


class ConfigTests(unittest.TestCase):
    def write(self, data):
        path = Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def baseConfig(self, **overrides):
        data = {"workspaceId": WORKSPACE, "auth": {"tenantId": "t", "clientId": "c"},
                "sharepoint": {"siteUrl": "https://contoso.sharepoint.com/sites/BI",
                               "libraryName": "Reportes PBIX"}}
        data.update(overrides)
        return data

    def testCentralWorkspaceIsRequired(self):
        self.assertEqual(loadSettings(self.write(self.baseConfig(workspaceId=WORKSPACE.upper()))).defaultWorkspaceId,
                         WORKSPACE)
        for value in (None, "", "Publicación Web"):
            with self.assertRaises(ValueError):
                loadSettings(self.write(self.baseConfig(workspaceId=value)))


if __name__ == "__main__":
    unittest.main()
