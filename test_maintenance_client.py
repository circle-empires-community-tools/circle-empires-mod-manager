"""Isolated client-contract checks, using simulated accounts and response streams."""
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import URLError

from dev_paths import temporary_directory
from maintenance_client import BASE, FRAMEWORK, MaintenanceClient, manager_metadata, permissions, grant_snapshot
from i18n import display_mod, get_language, set_language


ACCOUNT = {"account_id": "testdev", "name": "developer", "role": "developer", "authors": ["Other"]}
TOKEN = {"Authorization": "Bearer " + "a" * 64}
UPLOAD = "1" * 32


class FakeAccounts:
    def __init__(self):
        self.account = ACCOUNT.copy()
        self.calls = []

    def authorization_for(self, service, **kwargs):
        return self.account, TOKEN

    def _request(self, operation, **options):
        self.calls.append((operation, options))
        if operation == "maintenance":
            return {"permissions": ["manager_release", "mod:" + FRAMEWORK],
                    "grant_revisions": {"manager_release": 4, "mod:" + FRAMEWORK: 5}, "owner": False}, None
        return {"revision": 1, "grants": [{"account_id": "testdev", "permission": "manager_release"}]}, None

    @staticmethod
    def _json(response, limit):
        return json.loads(response.read(limit + 1))

    def reject_headers(self, *_):
        self.account = None


class FakeService:
    base = "https://test.example.invalid"

    def __init__(self):
        self.opener = self
        self.replies = {}
        self.calls = []

    def open(self, request, timeout=None):
        route = request.full_url.removeprefix(self.base)
        data = request.data
        body = data.read() if hasattr(data, "read") else json.loads(data) if data else None
        key = request.method, route
        self.calls.append((key, dict(request.header_items()), body))
        reply = self.replies[key]
        if isinstance(reply, Exception):
            raise reply
        return BytesIO(json.dumps(reply).encode("utf-8"))

    def upload_mod(self, source, token, sha, **options):
        self.calls.append(("mod", options))
        return {"sha256": sha}


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="maintenance-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.accounts = FakeAccounts()
        self.service = FakeService()
        self.client = MaintenanceClient({"account": ACCOUNT, "headers": TOKEN,
                                         "client": self.accounts, "service": self.service})
        self.source = self.root / "manager.exe"
        self.source.write_bytes(b"MZ" + b"x" * 1200)
        self.metadata = manager_metadata(self.source, "1.4.0", "中 / en", 8, "a" * 40)
        self.release = {key: self.metadata[key] for key in ("version", "sha256", "size", "notes")}
        self.draft = {"upload_id": UPLOAD, **{key: self.metadata[key] for key in ("version", "sha256", "size", "expected_revision")},
                      "status": "pending"}
        self.receipt = {**self.release, "revision": 9, "committed": True, "mirror_status": "pending"}
        self.url = BASE + "/releases/" + UPLOAD

    def test_permissions_and_revocation(self):
        self.assertEqual(self.client.capabilities()["grant_revisions"]["manager_release"], 4)
        self.assertEqual(self.accounts.calls[-1][0], "maintenance")
        snapshot = self.client.set_grant("testdev", "manager_release", True, 0)
        self.assertEqual(snapshot["revision"], 1)
        self.assertTrue(self.accounts.calls[-1][1]["device_admin"])
        self.assertTrue(self.accounts.calls[-1][1]["data"]["enabled"])
        for invalid in ({"permissions": ["invented"], "grant_revisions": {"invented": 1}, "owner": False},
                        {"permissions": ["manager_release"], "grant_revisions": {"manager_release": True}, "owner": False}):
            with self.assertRaises(ValueError):
                permissions(invalid)
        with self.assertRaises(ValueError):
            grant_snapshot({"revision": True, "grants": []})
        self.accounts.account = None
        with self.assertRaises(RuntimeError):
            self.client.capabilities()

    def test_manager_publish(self):
        self.service.replies.update({
            ("POST", BASE + "/releases"): self.draft,
            ("PUT", self.url + "/artifact"): {**self.draft, "status": "uploaded"},
            ("POST", self.url + "/publish"): self.receipt,
        })
        observed = []
        self.assertEqual(self.client.complete_release(self.source, self.metadata, on_draft=observed.append), self.receipt)
        self.assertEqual(observed, [UPLOAD])
        self.assertEqual(self.service.calls[0][2], self.metadata)
        self.assertEqual(self.service.calls[1][2], self.source.read_bytes())
        self.assertEqual(self.service.calls[1][1]["Content-length"], str(self.metadata["size"]))
        self.assertEqual(self.service.calls[2][2], {})

    def test_unknown_commit_and_existing_draft(self):
        self.service.replies.update({
            ("GET", self.url): {"upload_id": UPLOAD, "status": "published", **self.receipt},
            ("POST", self.url + "/publish"): URLError("connection lost"),
        })
        self.assertEqual(self.client.publish_release(UPLOAD, self.metadata)["sha256"], self.receipt["sha256"])
        self.assertEqual(self.client.complete_release(self.source, self.metadata, UPLOAD)["revision"], 9)
        calls = [key for key, *_ in self.service.calls]
        self.assertNotIn(("PUT", self.url + "/artifact"), calls)

    def test_changed_file_and_draft(self):
        self.source.write_bytes(b"MZ" + b"different" * 200)
        with self.assertRaises(ValueError):
            self.client.upload_release(UPLOAD, self.source, self.metadata)
        self.service.replies[("POST", BASE + "/releases")] = {**self.draft, "expected_revision": 7}
        with self.assertRaises(ValueError):
            self.client.create_release(self.metadata)

    def test_shared_mod_headers(self):
        mod = {"id": FRAMEWORK, "author": "Original", "name": "Framework", "version": "0.1.5", "sha256": "b" * 64}
        baseline = {"package": {**mod, "package_name": "Framework", "name": "Display name", "version": "0.1.4",
                                "sha256": "c" * 64}, "metadata_revision": 3, "revision": 2}
        with patch("maintenance_client.package_meta", return_value=mod):
            self.client.publish_mod(self.source, mod, baseline, 7, ["other"])
        self.assertEqual(self.service.calls[-1][1]["maintenance"], {
            "X-CE2-Expected-SHA256": "c" * 64, "X-CE2-Expected-Metadata-Revision": "3",
            "X-CE2-Grant-Revision": "7"})
        route = "/ce2/v1/shop/author/mods/" + FRAMEWORK
        self.service.replies[("PATCH", route)] = {"package": baseline["package"]}
        self.client.update_mod_metadata(FRAMEWORK, baseline, 7, {"description": "new", "listed": False})
        self.assertEqual(self.service.calls[-1][2]["expected_revision"], 2)
        self.assertEqual(self.service.calls[-1][1]["X-ce2-grant-revision"], "7")

    def test_version_aware_official_titles(self):
        previous = get_language()
        self.addCleanup(set_language, previous)
        for ident, old, new, old_label, old_english, new_zh, new_en in (
            (FRAMEWORK, "0.1.4", "0.1.5", "梓奇的mod基础框架", "ZiQi's Mod Framework", "Mod 基础框架", "Mod Framework"),
            ("cn.ziqi.ce2.online", "0.1.37", "0.1.38", "梓奇的联机服务 Mod", "ZiQi's Online Services", "联机服务 Mod", "Online Services"),
        ):
            base = {"id": ident, "author": "Original", "name": "Internal", "label": old_label, "version": old}
            for language, prior, renamed in (("zh", old_label, new_zh), ("en", old_english, new_en)):
                set_language(language)
                self.assertEqual(display_mod(base)["label"], prior)
                result = display_mod({**base, "version": new})
                self.assertEqual(result["label"], renamed)
                self.assertEqual(result["name"], base["name"])
                self.assertEqual(result["id"], base["id"])
                self.assertEqual(result["author"], base["author"])


if __name__ == "__main__":
    unittest.main()
