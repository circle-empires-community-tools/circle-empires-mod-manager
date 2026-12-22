"""Regress cross-instance DPAPI session CAS and explicit-game updater restarts."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from account_client import AccountClient, AccountError
import app_update
from core import Service
from dev_paths import temporary_directory


def session(name, token):
    return {"account": {"account_id": name, "name": name, "role": "developer", "authors": [name]},
            "session_token": token * 64, "expires_at": time.time() + 3600}


class Reply(BytesIO):
    status = 200


class AccountCAS(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="account-cas-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = Service("https://accounts.fixture.invalid")
        self.account = AccountClient(self.service, self.root)
        self.account._save_session(session("first", "a"))

    def test_cross_process_late_success_and_old_authorization(self):
        prior, prior_headers = self.account.authorization_for(self.service)

        def delayed(_):
            # Separate Python process writes the same Windows DPAPI account root while this login is pending.
            code = (
                "from account_client import AccountClient; from core import Service; "
                "from pathlib import Path; from test_account_update_r2 import session; import sys; "
                "AccountClient(Service('https://accounts.fixture.invalid'), Path(sys.argv[1]))."
                "_save_session(session('newer','b'))"
            )
            subprocess.run([sys.executable, "-B", "-c", code, str(self.root)], check=True)
            return Reply(json.dumps(session("late", "c")).encode())

        self.service.opener = SimpleNamespace(open=lambda request, **_: delayed(request))
        with self.assertRaises(AccountError) as error:
            self.account.login("late", "fixture-password")
        self.assertEqual(error.exception.code, "session_changed")
        self.assertEqual(self.account.current_account["account_id"], "newer")
        self.assertEqual(AccountClient(self.service, self.root).current_account["account_id"], "newer")
        self.assertEqual(self.account.authorization_for(self.service, account_id=prior["account_id"]), (None, {}))
        self.account.reject_headers(self.service, prior_headers)
        self.assertEqual(self.account.current_account["account_id"], "newer")

    def test_newer_operation_reserved_before_older_reply(self):
        first_service = self.service
        second_service = Service(first_service.base)
        second = AccountClient(second_service, self.root)
        entered, release_old, second_entered, release_new = (threading.Event() for _ in range(4))
        outcome = []

        def reply(entered_event, release_event, value):
            entered_event.set()
            if not release_event.wait(5):
                raise RuntimeError("fixture timeout")
            return Reply(json.dumps(value).encode())

        first_service.opener = SimpleNamespace(open=lambda *_, **__: reply(entered, release_old, session("late", "c")))
        second_service.opener = SimpleNamespace(open=lambda *_, **__: reply(second_entered, release_new, session("newer", "b")))

        def login(client, name):
            try:
                outcome.append((name, client.login(name, "fixture-password")))
            except AccountError as error:
                outcome.append((name, error.code))

        a = threading.Thread(target=login, args=(self.account, "late"))
        b = threading.Thread(target=login, args=(second, "newer"))
        a.start()
        self.assertTrue(entered.wait(5))
        b.start()
        self.assertTrue(second_entered.wait(5))
        release_old.set()
        a.join(5)
        self.assertEqual(outcome, [("late", "session_changed")])
        self.assertEqual(self.account.current_account["account_id"], "first")
        release_new.set()
        b.join(5)
        self.assertEqual(self.account.current_account["account_id"], "newer")
        self.assertEqual(second.current_account["account_id"], "newer")

    def test_newer_failure_keeps_committed_session_and_forget(self):
        second = AccountClient(self.service, self.root)
        self.account._save_session(session("latest", "b"))
        self.assertEqual(second.current_account["account_id"], "latest")

        def fail(request, **_):
            raise HTTPError(request.full_url, 401, "fixture", {}, BytesIO(b'{"error":"invalid_credentials"}'))

        self.service.opener = SimpleNamespace(open=fail)
        with self.assertRaises(AccountError):
            second.login("other", "wrong-password")
        self.assertEqual(self.account.current_account["account_id"], "latest")
        self.assertEqual(second.current_account["account_id"], "latest")
        second.forget()
        self.assertIsNone(self.account.current_account)
        self.assertIsNone(second.current_account)


class UpdateSelection(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="update-selection-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / "manager.exe"
        self.target.write_bytes(b"MZ" + b"x" * 1100)
        self.package = self.root / "new.exe"
        self.package.write_bytes(b"MZ" + b"y" * 1100)
        self.release = {"available": True, "version": "9.0.0", "sha256": app_update.sha(self.package),
                        "size": self.package.stat().st_size, "notes": "fixture"}
        self.selection = self.root / "game-selection.json"
        self.selection.write_text('{"game_id":"ce2"}')

    def prepare(self, game):
        with patch.object(sys, "frozen", True, create=True), patch("app_update.subprocess.Popen") as spawn:
            app_update.prepare(self.package, self.release, self.root, executable=self.target, game_id=game)
        args = spawn.call_args.args[0]
        self.assertEqual(args[-2:], ["--game-id", game])
        return Path(args[2])

    def run_plan(self, game, *, rollback=False, legacy=False, invalid=False):
        path = self.prepare(game)
        plan = json.loads(path.read_text(encoding="utf-8"))
        if legacy:
            plan.pop("game_id")
        if invalid:
            plan["game_id"] = "unregistered"
        path.write_text(json.dumps(plan), encoding="utf-8")
        calls = []

        def start(args, **_):
            calls.append(args)
            if "--updated-ack" in args and not rollback:
                ack = {"token": path.parent.name, "version": self.release["version"], "sha256": self.release["sha256"]}
                Path(args[2]).write_text(json.dumps(ack), encoding="utf-8")
            return SimpleNamespace(poll=lambda: 1)

        before = app_update.sha(self.target)
        with patch.object(app_update, "ROOT", self.root), patch("app_update.process_alive", return_value=False), \
                patch("core.game_pids", return_value=[]) as pids, \
                patch("app_update.subprocess.run", return_value=SimpleNamespace(returncode=0)) as probe, \
                patch("app_update.subprocess.Popen", side_effect=start):
            result = app_update.run_worker(path)
        if invalid:
            self.assertEqual(result, 1)
            self.assertFalse(calls)
            self.assertFalse(probe.called)
        else:
            expected = [] if legacy else ["--game-id", game]
            self.assertEqual(result, int(rollback))
            self.assertEqual(probe.call_args.args[0][2:], expected)
            self.assertEqual(calls[0][4:], expected)
            if rollback:
                self.assertEqual(calls[-1][1:], expected)
            self.assertTrue(all(call.kwargs.get("all_games") for call in pids.call_args_list))
        self.assertEqual(app_update.sha(self.target), before if rollback or invalid else self.release["sha256"])
        self.assertEqual(self.selection.read_text(), '{"game_id":"ce2"}')

    def test_explicit_rivals_update(self):
        self.run_plan("rivals")

    def test_explicit_rivals_rollback(self):
        self.run_plan("rivals", rollback=True)

    def test_historical_plan(self):
        self.run_plan("rivals", legacy=True)

    def test_invalid_game_plan(self):
        self.run_plan("rivals", invalid=True)

    def test_any_running_game_blocks_replacement(self):
        path = self.prepare("rivals")
        before = app_update.sha(self.target)
        with patch.object(app_update, "ROOT", self.root), patch("app_update.process_alive", return_value=False), \
                patch("core.game_pids", side_effect=[[], [123]]) as pids, \
                patch("app_update.subprocess.run", return_value=SimpleNamespace(returncode=0)), \
                patch("app_update.subprocess.Popen") as spawn:
            self.assertEqual(app_update.run_worker(path), 1)
        self.assertFalse(spawn.called)
        self.assertEqual(app_update.sha(self.target), before)
        self.assertTrue(all(call.kwargs.get("all_games") for call in pids.call_args_list))


if __name__ == "__main__":
    unittest.main()
