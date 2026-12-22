"""Isolated storage, routing, bootstraps and UI-selection regressions."""
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from account_client import AccountClient
import core
from core import Service, Store, bootstrap, launch_game, stage
from dev_paths import temporary_directory
from game_context import game_root
from game_definition import GAMES, pe_machine
from manager_feedback import encode_feedback_image, submit_feedback
from PIL import Image


class Reply(BytesIO):
    status = 201


class Opener:
    def __init__(self):
        self.calls = []
        self.payload = {}

    def open(self, request, timeout=None):
        body = request.data
        if hasattr(body, "read"):
            body = body.read()
        self.calls.append((request.full_url, request.get_method(), request.header_items(), body))
        return Reply(json.dumps(self.payload).encode("utf-8"))


class MultiGameTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="multigame-client-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.global_root = self.root / "historical"

    def canonical(self, game):
        target = self.root / f"{game}.zip"
        desc = {"schema": 1, "id": "same.example", "author": "Example", "game_build": "1.0.0",
                "game_sha256": game[0] * 64 if game == "ce2" else "d" * 64,
                "entry": "plugins/example.dll", "title": "Example"}
        if game == "rivals":
            desc["game_id"] = game
        # "c" and "d" are both hexadecimal.
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"name": "Example", "version_number": "1.0.0", "dependencies": []}))
            archive.writestr("ce2mod.json", json.dumps(desc))
            archive.writestr("README.md", game)
            archive.writestr("icon.png", b"")
            archive.writestr("plugins/example.dll", game.encode())
        return target

    def store(self, game):
        return Store(game_root(self.global_root, game), game_id=game, global_root=self.global_root)

    def install(self, store, path):
        meta = store.install(path)
        selection = {meta["id"]: meta["version"]}
        store.change_members(store.state["selected"], selection, selection)
        return meta

    def test_same_id_versions_profiles_and_library_are_separate(self):
        ce2 = self.store("ce2")
        ce2_package = self.canonical("ce2")
        rivals_package = self.canonical("rivals")
        first = self.install(ce2, ce2_package)
        prior_profiles = ce2.file.read_bytes()
        rivals = self.store("rivals")
        second = self.install(rivals, rivals_package)
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.assertEqual(ce2.file.read_bytes(), prior_profiles)
        self.assertEqual(ce2.resolve()[0][0]["game_id"], "ce2")
        self.assertEqual(rivals.resolve()[0][0]["game_id"], "rivals")
        with self.assertRaises(ValueError):
            rivals.install(ce2_package)
        with self.assertRaises(ValueError):
            ce2.install(rivals_package)
        with self.assertRaises(ValueError):
            rivals.set_package_directory(ce2.package_directory)
        for source, destination, game in ((ce2, rivals, "ce2"), (rivals, ce2, "rivals")):
            exported = self.root / f"{game}-profile.zip"
            source.export_profile(exported)
            with self.assertRaises(ValueError):
                destination.import_profile(exported)
            with zipfile.ZipFile(exported) as archive:
                profile = json.loads(archive.read("profile.json"))
                self.assertEqual(profile.get("game_id", "ce2"), game)

    def test_legacy_rivals_stages_verified_original_bytes(self):
        path = self.root / "legacy.zip"
        plugin = b"isolated plugin fixture"
        relative = "files/BepInEx/plugins/Test.dll"
        doc = {"schemaVersion": 1, "id": "local.rivals.test", "name": "Test", "version": "0.1.1",
               "kind": "plugin", "gameId": "circle-empires-rivals", "targetCoreFingerprints": ["f" * 64],
               "loaderRequirement": "BepInEx-x86-5.4.23.3", "dependencies": [], "conflicts": [],
               "files": [{"sourceRelativePath": relative, "targetRelativePath": "BepInEx/plugins/Test.dll",
                          "size": len(plugin), "sha256": hashlib.sha256(plugin).hexdigest()}]}
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mod.json", json.dumps(doc))
            archive.writestr(relative, plugin)
        store = self.store("rivals")
        meta = self.install(store, path)
        self.assertIsNone(meta["author"])
        self.assertIsNone(meta["game_sha256"])
        run = self.root / "rivals-run"
        staged = stage(store, store.resolve(), run)
        self.assertEqual(staged[0]["sha256"], hashlib.sha256(plugin).hexdigest())
        self.assertEqual((run / "BepInEx/plugins/000-local.rivals.test/Test.dll").read_bytes(), plugin)
        self.assertFalse((run / "BepInEx/plugins/CE2.Observer.dll").exists())
        self.assertEqual(json.loads((run / "profile.lock.json").read_text("utf-8"))["game_id"], "rivals")
        exported = self.root / "legacy-profile.zip"
        store.export_profile(exported)
        store.import_profile(exported)
        self.assertEqual(store.resolve()[0][0]["sha256"], meta["sha256"])
        original = self.store("ce2")
        self.install(original, self.canonical("ce2"))
        run_ce2 = self.root / "ce2-run"
        stage(original, original.resolve(), run_ce2)
        self.assertTrue((run_ce2 / "BepInEx/plugins/CE2.Observer.dll").is_file())
        self.assertNotIn("game_id", json.loads((run_ce2 / "profile.lock.json").read_text("utf-8")))

    def test_launcher_and_native_bootstrap_paths(self):
        for ident in ("ce2", "rivals"):
            definition = GAMES[ident]
            game = self.root / ident
            game.mkdir()
            run = self.root / (ident + "-run")
            run.mkdir()
            with patch.multiple(core, ACTIVE_GAME=ident, GAME=definition, APP_ID=definition.steam_app_id), \
                    patch("core.game_pids", return_value=set()), patch("core.loader_session_path", side_effect=lambda path: path), \
                    patch("core.subprocess.Popen", return_value=SimpleNamespace()) as spawn:
                bootstrap(game, self.root / "ownership")
                self.assertEqual(pe_machine(game / "winhttp.dll"), definition.native_machine)
                launch_game(Path("steam.exe"), game, run, managed=True)
                args = spawn.call_args.args[0]
                self.assertEqual(args[1:3], ["-applaunch", definition.steam_app_id])
                self.assertIn("--doorstop-target-assembly", args)
                self.assertEqual("--ce2-launch-mode" in args, ident == "ce2")
                launch_game(Path("steam.exe"), game, run, managed=False)
                self.assertEqual(spawn.call_args.args[0], ["steam.exe", "-applaunch", definition.steam_app_id])
                if ident == "rivals":
                    with self.assertRaises(ValueError):
                        launch_game(Path("steam.exe"), game, run, managed=True, endpoint={"invalid": True})
                self.assertTrue(bootstrap(game, self.root / "ownership", restore=True))
                self.assertFalse((game / "winhttp.dll").exists())

    def test_global_account_and_game_scoped_cloud_catalog_feedback(self):
        ce2, rivals = Service("https://fixture.example.invalid", game_id="ce2"), Service("https://fixture.example.invalid", game_id="rivals")
        ce2.opener, rivals.opener = Opener(), Opener()
        account = {"account_id": "example", "name": "Example", "role": "developer", "authors": ["Example"]}
        first = AccountClient(ce2, self.global_root)
        first._save_session({"account": account, "session_token": "a" * 64, "expires_at": time.time() + 3600})
        second = AccountClient(rivals, self.global_root)
        self.assertEqual(first.headers(), second.headers())
        first.get_config()
        second.get_config()
        self.assertTrue(ce2.opener.calls[-1][0].endswith("/ce2/v1/accounts/config"))
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/accounts/config"))
        second.post_config({"changes": []})
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/accounts/config"))
        self.assertEqual(rivals.opener.calls[-1][1], "POST")
        rivals.opener.payload = {"packages": [{"game_id": "rivals", "id": "same.example"}]}
        rivals.json("/ce2/v1/shop/mods")
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/shop/mods"))
        rivals.opener.payload = {"packages": [{"game_id": "ce2", "id": "wrong"}]}
        with self.assertRaises(ValueError):
            rivals.json("/ce2/v1/shop/mods")
        rivals.opener.payload = {"report": "a" * 32}
        self.assertEqual(submit_feedback(rivals, {"schema": 2}), "a" * 32)
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/diagnostics"))
        rivals.opener.payload = {"report": "a" * 32, "attachment_count": 1}
        image = encode_feedback_image(Image.new("RGB", (2, 2)))
        self.assertEqual(submit_feedback(rivals, {"schema": 2}, (image,)), "a" * 32)
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/diagnostics"))
        self.assertIn(b"image-1.png", rivals.opener.calls[-1][3])
        path = self.canonical("rivals")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        rivals.opener.payload = {"sha256": sha}
        self.assertEqual(rivals.upload_mod(path, None, sha, auth=second.headers())["sha256"], sha)
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/games/rivals/shop/upload"))
        rivals.opener.payload = {"available": False}
        rivals.json("/ce2/v1/app/release")
        self.assertTrue(rivals.opener.calls[-1][0].endswith("/ce2/v1/app/release"))

    def test_global_root_remains_legacy_while_rivals_selects_separate_root(self):
        code = ("from core import GLOBAL_ROOT, ROOT, ACTIVE_GAME; from app_update import ROOT as UPDATE_ROOT; "
                "assert ACTIVE_GAME=='rivals' and ROOT==GLOBAL_ROOT/'games'/'rivals' and UPDATE_ROOT==GLOBAL_ROOT; "
                "print('global account and update root preserved')")
        result = subprocess.check_output([sys.executable, "-B", "-c", code, "--game-id", "rivals"], text=True)
        self.assertIn("preserved", result)

    def test_selector_remembers_and_relaunches_idle_manager(self):
        import manager

        class Choice:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        app = SimpleNamespace(game_choice=Choice(manager.game_labels()["rivals"]), session=None, agent=None,
                              update_busy=False, mod_downloads=set(), active_library_downloads=set(),
                              mod_update_busy=set(), report_busy=False, account_ui=SimpleNamespace(busy=False),
                              subscriptions=SimpleNamespace(busy=False), sync=None, catalog_window=None,
                              game_activity=lambda pids, _: "running" if pids else "idle",
                              save_window_layout=lambda: None, root=SimpleNamespace(destroy=lambda: None))
        with patch.multiple(manager, ACTIVE_GAME="ce2", GLOBAL_ROOT=self.global_root), \
                patch("manager.game_pids", return_value=set()), patch("manager.subprocess.Popen") as start:
            manager.Manager.switch_game(app)
            self.assertEqual(json.loads((self.global_root / "game-selection.json").read_text("utf-8")),
                             {"game_id": "rivals"})
            self.assertEqual(start.call_args.args[0][-2:], ["--game-id", "rivals"])
        with patch.multiple(manager, ACTIVE_GAME="ce2", GLOBAL_ROOT=self.global_root), \
                patch("manager.game_pids", return_value={123}), patch("manager.subprocess.Popen") as start:
            with self.assertRaises(RuntimeError):
                manager.Manager.switch_game(app)
            self.assertEqual(app.game_choice.get(), manager.game_labels()["ce2"])
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
