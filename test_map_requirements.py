"""Real local Agent handoff and exact subscription planning without a running game."""
from http.client import HTTPConnection
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from urllib.parse import parse_qs, urlsplit

from dev_paths import temporary_directory
from manager_subscriptions import SubscriptionController
from map_requirements import MAP_MOD, exact_packages, parse_requirements
from online_agent import Agent


def package(ident, number="1.0.0", digest="a"):
    return {"id": ident, "version": number, "sha256": digest * 64, "name": ident,
            "author": "Fixture", "package_name": ident, "dependencies": [],
            "dependency_rules": [], "game_id": "ce2"}


def request(mods):
    return {"action": "map_required_mods", "proposal_sha256": "e" * 64,
            "map_sha256": "f" * 64, "mods": mods}


class PublicCatalog:
    game_id = "ce2"

    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def json(self, route, **kwargs):
        self.calls.append(route)
        query = parse_qs(urlsplit(route).query)
        return {"packages": [row for row in self.rows
                             if row["id"] == query["id"][0] and row["version"] == query["version"][0]]}


class MapRequirementsTests(unittest.TestCase):
    def test_exact_catalog_and_validation(self):
        maps = package(MAP_MOD)
        other = package("fixture.extra", "2.0.0", "b")
        catalog = PublicCatalog([maps, package(MAP_MOD, "2.0.0"), other])
        selection = request([{"id": MAP_MOD, "version": "1.0.0", "package_sha256": "a" * 64},
                             {"id": "fixture.extra", "version": "2.0.0"}])
        self.assertEqual(exact_packages(catalog, parse_requirements(json.dumps(selection).encode())), [maps, other])
        self.assertTrue(all(urlsplit(route).path == "/ce2/v1/shop/packages" for route in catalog.calls))
        for bad in [
            request([{"id": MAP_MOD, "version": "1.0.0"}]),
            request([{"id": MAP_MOD, "version": "1.0.0", "package_sha256": "a" * 64, "url": "https://example.invalid"}]),
            request([{"id": "fixture.extra", "version": "1.0.0"}, {"id": "FIXTURE.EXTRA", "version": "1.0.0"}]),
            request([{"id": "fixture.extra", "version": "latest"}]),
            request([{"id": "a" + str(i), "version": "1.0.0"} for i in range(129)]),
        ]:
            with self.assertRaises(ValueError):
                parse_requirements(json.dumps(bad).encode())
        selection["mods"][0]["package_sha256"] = "b" * 64
        with self.assertRaises(ValueError):
            exact_packages(catalog, selection)
        with self.assertRaises(ValueError):
            exact_packages(catalog, selection, current=lambda: False)

    def test_agent_accepts_full_clicked_set_even_without_map_bridge(self):
        received = []
        journal = SimpleNamespace(record=lambda *_, **__: None)
        agent = Agent("", journal, on_map_requirements=received.append)
        endpoint = agent.start()
        self.addCleanup(agent.close)
        host = urlsplit(endpoint["url"]).netloc

        def send(value, *, headers=None, raw=None):
            conn = HTTPConnection(host, timeout=5)
            try:
                conn.request("POST", "/action", body=raw or json.dumps(value).encode(),
                             headers={"Authorization": "Bearer " + endpoint["token"],
                                      "Content-Type": "application/json", **(headers or {})})
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        mods = [{"id": MAP_MOD, "version": "1.0.0", "package_sha256": "a" * 64}]
        mods += [{"id": f"fixture.{i}." + "x" * 75, "version": "1.0.0", "package_sha256": "b" * 64}
                 for i in range(127)]
        clicked = request(mods)
        self.assertGreater(len(json.dumps(clicked)), 8192)
        self.assertEqual(send(clicked, headers={"Origin": "null"})[0], 403)
        self.assertEqual(send(clicked, headers={"Authorization": "Bearer invalid"})[0], 403)
        bad = {**clicked, "url": "https://example.invalid"}
        self.assertFalse(json.loads(send(bad)[1])["ok"])
        status, result = send(clicked)
        self.assertEqual((status, json.loads(result)), (202, {"ok": True, "queued": True}))
        self.assertEqual(received, [clicked])
        self.assertFalse(json.loads(send(clicked)[1])["ok"])
        self.assertEqual(received, [clicked])
        self.assertEqual(send({"action": "diagnostics", "padding": "x" * 9000})[0], 413)

    def test_batch_download_then_apply_after_exit_using_normal_controller(self):
        with temporary_directory(prefix="map-subscriptions-") as directory:
            root = Path(directory)
            items = [package(MAP_MOD), package("fixture.extra", "2.0.0", "b")]
            store = SimpleNamespace(root=root, game_id="ce2", packages={},
                                    state={"selected": "default", "profiles": {"default": {}},
                                           "members": {"default": {}}})
            store._commit_state = lambda state: setattr(store, "state", state)
            running = [True]
            completed = []

            def download(meta, done, _failure):
                store.packages[(meta["id"], meta["version"])] = (meta, root / "fixture.zip")
                done()

            def later(work, success, failure):
                try:
                    success(work())
                except Exception as exc:
                    failure(str(exc))

            app = SimpleNamespace(store=store, service=PublicCatalog(items), later=later,
                                  download_mod=download, refresh=lambda: None)
            controller = SubscriptionController(app, running=lambda: running[0])
            controller.subscribe_map_requirements(items, completed=lambda: completed.append(True))
            self.assertEqual(set(store.packages), {(row["id"], row["version"]) for row in items})
            self.assertEqual(store.state["members"]["default"], {})
            self.assertEqual(set(controller.state.mods), {row["id"] for row in items})
            self.assertEqual(completed, [])
            running[0] = False
            controller.poll()
            self.assertEqual(store.state["members"]["default"], {row["id"]: row["version"] for row in items})
            self.assertEqual(store.state["profiles"]["default"], {})
            self.assertEqual(completed, [True])


if __name__ == "__main__":
    unittest.main()
