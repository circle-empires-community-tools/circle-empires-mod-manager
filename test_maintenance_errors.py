"""Exact-session restricted-state transitions and legacy shop error display."""
from io import BytesIO
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from account_client import AccountClient
from core import Service, ServerOperationError
from dev_paths import temporary_directory
from i18n import get_language, set_language
from maintenance_client import FRAMEWORK, MaintenanceClient, MaintenanceError


class Response(BytesIO):
    def __init__(self, value, status=200):
        super().__init__(json.dumps(value).encode("utf-8"))
        self.status = status


class Opener:
    def __init__(self):
        self.action = None

    def open(self, request, timeout=None):
        return self.action(request)


class ErrorTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="maintenance-errors-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = Service("https://maintenance.example.invalid")
        self.service.opener = Opener()
        self.accounts = AccountClient(self.service, self.root)
        self.account = {"account_id": "test", "name": "testdev", "role": "developer", "authors": ["Test"]}
        self.accounts._save_session(self.session())
        self.previous_language = get_language()
        self.addCleanup(set_language, self.previous_language)

    def session(self, token="a", account=None):
        return {"account": dict(account or self.account), "session_token": token * 64, "expires_at": time.time() + 3600}

    def client(self):
        account, headers = self.accounts.authorization_for(self.service)
        return MaintenanceClient({"account": account, "headers": headers, "service": self.service, "client": self.accounts})

    @staticmethod
    def error(status, body):
        def respond(request):
            raise HTTPError(request.full_url, status, "Synthetic response", {}, BytesIO(body))
        return respond

    def restricted(self):
        self.assertTrue(self.accounts.current_account["password_change_required"])
        self.assertIsNone(self.accounts.account)
        self.assertEqual(self.accounts.headers_for(self.service), {})
        self.assertTrue(AccountClient(self.service, self.root).current_account["password_change_required"])

    def test_maintenance_restricts_current_and_recovers(self):
        self.service.opener.action = self.error(403, b'{"error":"password_change_required"}')
        with self.assertRaises(MaintenanceError) as raised:
            self.client().manager_state()
        self.assertEqual(raised.exception.code, "password_change_required")
        self.restricted()
        self.service.opener.action = lambda _: Response(self.session("b"))
        self.accounts.change_password("new-password")
        self.assertEqual(self.accounts.account, self.account)
        self.assertEqual(AccountClient(self.service, self.root).account, self.account)
        self.service.opener.action = lambda _: Response({}, 204)
        self.accounts.logout()
        self.assertIsNone(self.accounts.current_account)
        self.assertFalse(self.accounts.session_file.exists())

    def test_late_or_wrong_origin_response_cannot_restrict_current(self):
        old = self.client()
        def late(request):
            self.accounts._save_session(self.session("b", {**self.account, "account_id": "new"}))
            return self.error(403, b'{"error":"password_change_required"}')(request)
        self.service.opener.action = late
        with self.assertRaises(MaintenanceError):
            old.manager_state()
        self.assertEqual(self.accounts.account["account_id"], "new")
        self.accounts.require_password_change_for(Service("https://other.example.invalid"),
                                                  self.accounts.headers_for(self.service))
        self.assertFalse(self.accounts.current_account.get("password_change_required", False))

    def test_permissions_and_legacy_conflict_are_localized(self):
        for language in ("zh", "en"):
            set_language(language)
            self.service.opener.action = self.error(403, b'{"error":"author_not_owned"}')
            with self.assertRaises(MaintenanceError) as permission:
                self.client().mod_state(FRAMEWORK)
            self.assertIn("无权维护" if language == "zh" else "not authorized", str(permission.exception))
            self.assertEqual(self.accounts.account, self.account)
            self.service.opener.action = self.error(409, "作者修订或最新版本已变化，请重新读取".encode("utf-8"))
            with self.assertRaises(MaintenanceError) as conflict:
                self.client().request("/ce2/v1/shop/author/mods/" + FRAMEWORK, data={}, method="PATCH")
            self.assertEqual(conflict.exception.code, "revision_conflict")
            self.assertIn("刷新" if language == "zh" else "Refresh", str(conflict.exception))
            self.assertEqual(self.accounts.account, self.account)

    def test_shared_upload_uses_same_error_transition(self):
        import hashlib
        path = self.root / "mod.zip"
        path.write_bytes(b"fixture")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        metadata = {"id": FRAMEWORK, "author": "Original", "name": "Framework", "version": "0.1.5", "sha256": sha}
        baseline = {"package": {**metadata, "name": "Display", "package_name": "Framework", "version": "0.1.4",
                                "sha256": "c" * 64}, "metadata_revision": 2}
        self.service.opener.action = self.error(403, b'{"error":"author_not_owned"}')
        with patch("maintenance_client.package_meta", return_value=metadata), self.assertRaises(MaintenanceError) as denied:
            self.client().publish_mod(path, metadata, baseline, 1, None)
        self.assertEqual(denied.exception.code, "author_not_owned")
        self.assertEqual(self.accounts.account, self.account)
        self.service.opener.action = self.error(403, b'{"error":"password_change_required"}')
        with patch("maintenance_client.package_meta", return_value=metadata), self.assertRaises(MaintenanceError):
            self.client().publish_mod(path, metadata, baseline, 1, None)
        self.restricted()
        self.service.opener.action = self.error(403, "无权操作".encode())
        with self.assertRaises(ServerOperationError) as ordinary:
            self.service.upload_mod(path, "a" * 64, sha)
        self.assertIsNone(ordinary.exception.code)


if __name__ == "__main__":
    unittest.main()
