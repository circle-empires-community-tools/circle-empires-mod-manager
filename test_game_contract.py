from hashlib import sha256
import json
from pathlib import Path
import struct
import unittest
import zipfile

from dev_paths import temporary_directory
from game_definition import CE2, RIVALS, locate_install, pe_machine
from legacy_rivals import import_legacy_rivals
from package_format import package_meta


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="multigame-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def canonical(self, game=None, *, explicit=False, ts_extra=None, raw_ce=None):
        target = self.root / "canonical.zip"
        ce = {"schema": 1, "id": "example.mod", "author": "Example", "game_build": "1.0.0",
              "game_sha256": "a" * 64, "entry": "plugins/example.dll"}
        if explicit:
            ce["game_id"] = game
        ts = {"name": "Example", "version_number": "1.0.0", "dependencies": [], **(ts_extra or {})}
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("manifest.json", json.dumps(ts))
            archive.writestr("ce2mod.json", raw_ce if raw_ce is not None else json.dumps(ce))
            archive.writestr("README.md", "Example")
            archive.writestr("icon.png", b"")
            archive.writestr("plugins/example.dll", b"example")
        return target

    def test_default_and_explicit_game(self):
        for game, explicit, expected in ((None, False, "ce2"), ("ce2", True, "ce2"), ("rivals", True, "rivals")):
            path = self.canonical(game, explicit=explicit)
            before = path.read_bytes()
            meta = package_meta(path, expected_game_id=expected)
            self.assertEqual(meta["game_id"], expected)
            self.assertEqual(meta["sha256"], sha256(before).hexdigest())
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(package_meta(path), meta)
            with self.assertRaises(ValueError):
                package_meta(path, expected_game_id="ce2" if expected == "rivals" else "rivals")

    def test_unknown_and_ambiguous_game(self):
        for invalid in ("CE2", "Rivals", "", None, "other", True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                package_meta(self.canonical(invalid, explicit=True))
        with self.assertRaises(ValueError):
            package_meta(self.canonical(), expected_game_id="Rivals")
        with self.assertRaises(ValueError):
            package_meta(self.canonical("rivals", explicit=True, ts_extra={"game_id": "rivals"}))
        with self.assertRaises(ValueError):
            package_meta(self.canonical(raw_ce='{"game_id":"ce2","game_id":"rivals"}'))

    def legacy(self, *, target="BepInEx/plugins/example.dll", sha=None, extra=False):
        path = self.root / "legacy.zip"
        payload = b"Example DLL"
        source = "files/" + target
        doc = {"schemaVersion": 1, "id": "local.rivals.example", "name": "Example",
               "version": "0.1.1", "gameId": "circle-empires-rivals", "kind": "plugin",
               "targetCoreFingerprints": ["b" * 64], "loaderRequirement": "BepInEx-x86-5.4.23.3",
               "dependencies": [], "conflicts": [],
               "files": [{"sourceRelativePath": source, "targetRelativePath": target,
                          "size": len(payload), "sha256": sha or sha256(payload).hexdigest()}]}
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("mod.json", json.dumps(doc))
            archive.writestr(source, payload)
            if extra:
                archive.writestr("unexpected.txt", b"hidden content")
        return path

    def test_legacy_preserves_identity_and_uncertainty(self):
        path = self.legacy()
        before = path.read_bytes()
        meta = import_legacy_rivals(path)
        self.assertEqual(meta["game_id"], "rivals")
        self.assertEqual(meta["id"], "local.rivals.example")
        self.assertEqual(meta["version"], "0.1.1")
        self.assertEqual(meta["entry"], "plugins/example.dll")
        self.assertEqual(meta["target_core_fingerprints"], ["b" * 64])
        self.assertIsNone(meta["game_sha256"])
        self.assertIsNone(meta["game_build"])
        self.assertIsNone(meta["author"])
        self.assertEqual(meta["sha256"], sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(ValueError):
            package_meta(path, expected_game_id="rivals")
        for kwargs in ({"target": "../outside.dll"}, {"target": "BepInEx/core/unsafe.dll"},
                       {"sha": "0" * 64}, {"extra": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                import_legacy_rivals(self.legacy(**kwargs))

    def test_game_location_and_native_architecture(self):
        steam = self.root / "Steam"
        for definition in (CE2, RIVALS):
            game = steam / "steamapps/common" / definition.game_id
            runtime = game / definition.runtime_assembly
            runtime.parent.mkdir(parents=True)
            runtime.write_bytes(b"fake managed reference")
            header = bytearray(70)
            header[:2] = b"MZ"
            struct.pack_into("<I", header, 60, 64)
            header[64:68] = b"PE\0\0"
            struct.pack_into("<H", header, 68, definition.native_machine)
            exe = game / definition.executable
            exe.write_bytes(header)
            manifest = steam / "steamapps" / f"appmanifest_{definition.steam_app_id}.acf"
            manifest.write_text('"installdir" "' + definition.game_id + '"', encoding="utf-8")
            self.assertEqual(pe_machine(exe), definition.native_machine)
            self.assertEqual(locate_install(steam, definition), game.resolve())
            wrong = RIVALS if definition is CE2 else CE2
            self.assertIsNone(locate_install(steam, wrong, override=game))
            struct.pack_into("<H", header, 68, wrong.native_machine)
            exe.write_bytes(header)
            self.assertIsNone(locate_install(steam, definition))


if __name__ == "__main__":
    unittest.main()
