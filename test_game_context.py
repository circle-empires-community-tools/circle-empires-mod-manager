import json
from pathlib import Path
import unittest

from dev_paths import temporary_directory
from game_context import check_library_path, game_root, other_library_path, route_for_game, select_game


class GameContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory(prefix="game-context-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_selection_and_existing_root(self):
        self.assertEqual(select_game(self.root, ["manager.exe"]), "ce2")
        choice = self.root / "game-selection.json"
        choice.write_text('{"game_id":"rivals"}', encoding="utf-8")
        self.assertEqual(select_game(self.root, ["manager.exe"]), "rivals")
        self.assertEqual(select_game(self.root, ["manager.exe", "--game-id", "ce2"]), "ce2")
        self.assertEqual(select_game(self.root, ["manager.exe", "--game-id=ce2"]), "ce2")
        self.assertEqual(game_root(self.root, "ce2"), self.root)
        self.assertEqual(game_root(self.root, "rivals"), self.root / "games" / "rivals")
        self.assertEqual(choice.read_text("utf-8"), '{"game_id":"rivals"}')

    def test_bad_selection_and_explicit_flags(self):
        choice = self.root / "game-selection.json"
        for bad in ('{', '[]', '{}', '{"game_id":"CE2"}', '{"game_id":"unknown"}',
                    '{"game_id":null}', '{"game_id":"rivals","game_id":"ce2"}'):
            with self.subTest(bad=bad):
                choice.write_text(bad, encoding="utf-8")
                self.assertEqual(select_game(self.root, []), "ce2")
        for flags in (["--game-id"], ["--game-id", "other"], ["--game-id", "Rivals"],
                      ["--game-id="], ["--game-id", "ce2", "--game-id=rivals"]):
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                select_game(self.root, flags)
        with self.assertRaises(ValueError):
            game_root(self.root, "../other")

    def test_scoped_and_global_routes_preserve_queries(self):
        for suffix in ("shop/packages?q=%E7%8E%AF&x=one+two", "mods/index", "feedback",
                       "feedback/messages/8/attachments/0", "diagnostics",
                       "accounts/config?revision=1"):
            old = "/ce2/v1/" + suffix
            rival = "/ce2/v1/games/rivals/" + suffix
            ce2 = "/ce2/v1/games/ce2/" + suffix
            with self.subTest(suffix=suffix):
                self.assertEqual(route_for_game("ce2", old), old)
                self.assertEqual(route_for_game("ce2", ce2), ce2)
                self.assertEqual(route_for_game("rivals", old), rival)
                self.assertEqual(route_for_game("rivals", rival), rival)
                with self.assertRaises(ValueError):
                    route_for_game("ce2", rival)
                with self.assertRaises(ValueError):
                    route_for_game("rivals", ce2)
        for route in ("/ce2/v1/accounts/login", "/ce2/v1/accounts/maintenance",
                      "/ce2/v1/app/release/signed", "/ce2/v1/app/package/example"):
            self.assertEqual(route_for_game("ce2", route), route)
            self.assertEqual(route_for_game("rivals", route), route)
        query = "/ce2/v1/shop/packages?q=..%2Fgame&url=https%3A%2F%2Fexample.com"
        self.assertEqual(route_for_game("rivals", query), "/ce2/v1/games/rivals/shop/packages?q=..%2Fgame&url=https%3A%2F%2Fexample.com")

    def test_native_rooms_and_unsupported_namespaces(self):
        self.assertEqual(route_for_game("ce2", "/ce2/v1/rooms"), "/ce2/v1/rooms")
        self.assertEqual(route_for_game("ce2", "/ce2/v1/games/ce2/rooms/room123"),
                         "/ce2/v1/games/ce2/rooms/room123")
        self.assertEqual(route_for_game("ce2", "/ce2/v1/telemetry/sessions"),
                         "/ce2/v1/telemetry/sessions")
        for route in ("/ce2/v1/rooms", "/ce2/v1/games/rivals/rooms/room123",
                      "/ce2/v1/telemetry/sessions", "/ce2/v1/unknown",
                      "/ce2/v1/games/rivals/accounts/login", "/ce2/v1/games/rivals/app/release",
                      "/ce2/v1/games/rivals", "/ce2/v1/games/unknown/mods/index",
                      "/ce2/v1/accounts/config/extra"):
            with self.subTest(route=route), self.assertRaises(ValueError):
                route_for_game("rivals", route)

    def test_unsafe_route_paths_rejected(self):
        for route in ("https://host/ce2/v1/shop/mods", "//host/ce2/v1/shop/mods",
                      "/ce2/v1/../shop/mods", "/ce2/v1/shop/./mods", "/ce2/v1/shop//mods",
                      "/ce2/v1/shop/%2e%2e/mods", "/ce2/v1/%67ames/rivals/mods/index",
                      "/ce2/v1/shop/%2Fmods", "/ce2/v1/shop\\mods",
                      "/ce2/v1/shop/mods#x", "/ce2/v1/shop/mods\r\nx:1", "/ce2/v1/shop/ mod"):
            with self.subTest(route=route):
                for game in ("ce2", "rivals"):
                    with self.assertRaises(ValueError):
                        route_for_game(game, route)

    def test_library_separation_defaults_and_custom(self):
        rival_default = self.root / "games" / "rivals" / "packages"
        ce2_default = self.root / "packages"
        self.assertEqual(other_library_path(self.root, "ce2"), rival_default)
        self.assertEqual(other_library_path(self.root, "rivals"), ce2_default)
        self.assertEqual(check_library_path(ce2_default, self.root, "ce2"), ce2_default.resolve())
        self.assertEqual(check_library_path(rival_default, self.root, "rivals"), rival_default.resolve())
        for target in (rival_default, rival_default.parent, rival_default / "inside"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                check_library_path(target, self.root, "ce2")
        custom = self.root / "rivals-custom"
        profile = rival_default.parent / "profiles.json"
        profile.parent.mkdir(parents=True)
        profile.write_text(json.dumps({"package_directory": str(custom)}), encoding="utf-8")
        self.assertEqual(other_library_path(self.root, "ce2"), custom)
        for target in (custom, custom / "inside", custom.parent, rival_default):
            with self.subTest(target=target), self.assertRaises(ValueError):
                check_library_path(target, self.root, "ce2")
        self.assertEqual(check_library_path(ce2_default, self.root, "ce2"), ce2_default.resolve())
        self.assertFalse(ce2_default.exists())
        self.assertFalse(custom.exists())
        profile.write_text('{"package_directory":null}', encoding="utf-8")
        self.assertEqual(other_library_path(self.root, "ce2"), rival_default)


if __name__ == "__main__":
    unittest.main()
